"""Authentication: register, login, MFA, email verification, password reset."""
import logging
import uuid

import anyio
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import people
from app.config import settings
from app.db import SessionLocal, get_db, violated_constraint
from app.deps import get_authenticated_user, get_current_user, load_user_by_subject
from app.models import EmailVerification, Organization, User
from app.rate_limit import (
    LOGIN_ACCOUNT_LIMIT,  # noqa: F401 - importable from here as before
    AccountLimit,
    account_or_ip,
    client_ip,
    limiter,
    login_attempt,
    login_failed,
    login_succeeded,
    normalize_email,
)
from app.rbac import effective_roles
from app.schemas.auth import (
    ForgotPasswordRequest,
    LoginRequest,
    LoginResponse,
    MessageResponse,
    MFACodeRequest,
    MFAEnrollResponse,
    MFASetupResponse,
    MFAVerifyRequest,
    RefreshRequest,
    RefreshResponse,
    RegisteredMembership,
    RegisterRequest,
    RegisterResponse,
    ResetPasswordRequest,
    SignupJoinOut,
    TokenPairResponse,
    VerifyEmailCodeRequest,
    VerifyEmailCodeResponse,
    VerifyEmailLinkResponse,
    VerifyEmailTokenRequest,
)
from app.schemas.user import MeResponse, UserResponse
from app.security import (
    ADMIN_ROLES,
    CLUB_APPROVED,
    CLUB_DIRECTOR,
    INSTRUCTOR,
    PASSWORD_CLAIM,
    SELF_REGISTRATION_ROLES,
    STUDENT,
    TOKEN_REFRESH,
    TOKEN_TEMP_MFA,
    auth_time_of,
    born_of_mfa,
    code_attempts,
    create_access_token,
    create_refresh_token,
    create_temp_mfa_token,
    decode_claims,
    generate_mfa_secret,
    hash_password,
    password_changed,
    password_fingerprint,
    predates_cutoff,
    qr_code_data_url,
    require_auth_configured,
    totp_provisioning_uri,
    utcnow,
    validate_password_strength,
    verify_password,
    verify_totp,
)
from app.services import email as email_service
from app.services import clubs as club_service
from app.services import director_requests as director_request_service
from app.services import invitations as invitation_service
from app.services import join_intents
from app.services import ministries as ministry_service
from app.services import ministry_context
from app.services import notifications
from app.services import mfa as mfa_service
from app.services import device_tracker, site_context, verification
from app.services.audit import record_audit

logger = logging.getLogger(__name__)


async def _accept_or_400(db, **kwargs):
    try:
        return await invitation_service.accept(db, **kwargs)
    except HTTPException as exc:
        if exc.status_code == status.HTTP_404_NOT_FOUND:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, exc.detail) from exc
        raise


async def refresh_days_for(db: AsyncSession, user: User) -> int:
    """How long this account's session lasts. An administration role, whether the
    principal one or any other active assignment, gets the shorter lifetime."""
    if any(scoped.role in ADMIN_ROLES for scoped in await effective_roles(db, user)):
        return settings.REFRESH_TOKEN_EXPIRE_DAYS
    return settings.REFRESH_TOKEN_EXPIRE_DAYS_MEMBER


router = APIRouter(
    prefix="/api/v1/auth",
    tags=["auth"],
    dependencies=[Depends(require_auth_configured)],
)

# Per normalized e-mail, on top of the per-address decorators (docs/RATE_LIMITS.md). The login
# limits (LOGIN_ACCOUNT_LIMIT and, on the event node, per device) live in app.rate_limit.
REGISTER_ACCOUNT_LIMIT = AccountLimit("register", settings.RATE_LIMIT_REGISTER_ACCOUNT)
FORGOT_PASSWORD_ACCOUNT_LIMIT = AccountLimit("forgot-password", settings.RATE_LIMIT_FORGOT_PASSWORD_ACCOUNT)

FORGOT_PASSWORD_MESSAGE = "If the email exists, a password reset code has been sent"
INVALID_RESET_MESSAGE = "Invalid or expired reset code"


# ----------------------------------------------------------------------------
# Register / login / refresh / me
# ----------------------------------------------------------------------------
@router.post("/register", response_model=RegisterResponse, status_code=status.HTTP_201_CREATED)
@limiter.limit(settings.RATE_LIMIT_REGISTER)
async def register(
    request: Request,
    payload: RegisterRequest,
    background: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    started = int(utcnow().timestamp())  # the session's `auth_time`, as in `login`
    REGISTER_ACCOUNT_LIMIT.hit(payload.email)
    validate_password_strength(payload.password)

    if payload.birth_date and payload.birth_date > utcnow().date():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "birth_date cannot be in the future")

    if payload.role not in SELF_REGISTRATION_ROLES:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "This role cannot be self-assigned. Register and ask an administrator to grant it.",
        )

    if payload.organization_id:
        # Self-declared, a stranger could register as INSTRUCTOR of any club and read its
        # members. Joining a club is an invitation, an approved request or an administrator's act.
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "La pertenencia a una organización no se elige al registrarse: únete con una"
            " invitación o solicita unirte a un club.",
        )

    is_minor = people.is_minor(payload.birth_date, payload.is_minor)
    if is_minor and payload.role != STUDENT:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Minors can only register as STUDENT")

    # Before the checks of `club` and of the director requests, which would answer with their own.
    planned_join = None
    if payload.join is not None:
        planned_join = await join_intents.check(db, payload, minor=is_minor)

    if payload.club is not None:
        if payload.role != CLUB_DIRECTOR:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, "Only a CLUB_DIRECTOR can register a club"
            )
        if payload.organization_id:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, "Send either organization_id or club, not both"
            )
        if not payload.club.names_a_ministry:
            # Before any row is staged: a club request always names its ministry.
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY, ministry_service.MINISTRY_REQUIRED
            )
    if payload.event_director_request is not None and (
        payload.club is not None or payload.invitation_token or payload.role not in (CLUB_DIRECTOR, INSTRUCTOR)
    ):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Pide ser director de un club del evento o registra un club nuevo, no las dos cosas.",
        )
    if payload.club_director_request is not None and (
        payload.club is not None
        or payload.event_director_request is not None
        or payload.invitation_token
        or payload.role not in (CLUB_DIRECTOR, INSTRUCTOR)
    ):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Pide ser director de un club existente o registra un club nuevo, no las dos cosas.",
        )
    asks_for_a_club = (
        payload.event_director_request is not None or payload.club_director_request is not None
    )
    if payload.invitation_token and payload.club is not None:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Envía una invitación o el club a registrar, no las dos cosas.",
        )

    email = payload.email.strip().lower()
    existing = await db.execute(select(User.id).where(User.email == email))
    if existing.scalar_one_or_none():
        raise HTTPException(status.HTTP_409_CONFLICT, "Email already registered")

    if payload.organization_id:
        org = await db.get(Organization, payload.organization_id)
        if org is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Organization node not found")

    # The club site the visitor is on, for the verification mail. Read before anything is staged.
    brand = await site_context.email_brand_for_request(request, db)

    user = User(
        id=uuid.uuid4(),
        email=email,
        password_hash=await hash_password(payload.password),
        name=payload.name.strip(),
        # Asking for a club already in an event: an adult account; the club role arrives
        # with the administration's approval (never a director without a club).
        role=INSTRUCTOR if asks_for_a_club else payload.role,
        organization_id=payload.organization_id,
        is_minor=is_minor,
        birth_date=payload.birth_date,
        mfa_enabled=False,
        verification_status="PENDING",
        child_protection_completed=False,
        status="ACTIVE",
    )
    db.add(user)
    try:
        # The ORM has no relationship() metadata to order inserts by foreign
        # key, so the user row is flushed before the rows that reference it.
        await db.flush()
    except IntegrityError as exc:
        await db.rollback()
        if violated_constraint(exc) != "users_email_key":
            raise
        raise HTTPException(status.HTTP_409_CONFLICT, "Email already registered")

    # Still one transaction: user, verification token and audit row commit together.
    # The director's club too: a refused club (unknown association, duplicate
    # name) rolls the whole registration back. Same for the invitation: a bad
    # token must not leave an account behind.
    new_club = None
    if payload.club is not None:
        new_club = await club_service.stage_pending_club(db, user, payload.club, request)
    director_request = None
    # What the association's administrators are told after the commit (never failing this request).
    admin_notice = None
    if payload.event_director_request is not None:
        from app.services import event_onboarding

        director_request = await event_onboarding.request_director(
            db, user, payload.event_director_request.registration_id, request
        )
        admin_notice = await director_request_service.event_notice(
            db, payload.event_director_request.registration_id
        )
    if payload.club_director_request is not None:
        requested_club = await director_request_service.request_existing_club(
            db, user, payload.club_director_request.club_id, request
        )
        director_request = "requested_club"
        admin_notice = (
            director_request_service.NOTICE_DIRECTOR_REQUEST,
            requested_club,
            director_request_service.admin_requests_url(),
            None,
        )
    if new_club is not None:
        admin_notice = (
            director_request_service.NOTICE_CLUB_REQUEST,
            new_club,
            director_request_service.admin_pending_clubs_url(),
            None,
        )
    membership = club = consent_token = None
    if payload.invitation_token:
        # A bad link is a 400 here, not the 404 of `/join`: the client is
        # filling in a form, and no account must survive the refusal.
        membership, club, consent_token = await _accept_or_400(
            db,
            member=user,
            token=payload.invitation_token,
            guardian_email=payload.guardian_email,
            request=request,
        )
        if consent_token:
            await notifications.queue_consent_request(
                db,
                background,
                membership=membership,
                member=user,
                club=club,
                token=consent_token,
                recipients=await notifications.consent_recipients(db, membership, user),
            )
    if planned_join is not None:
        await join_intents.stage(db, user, planned_join, request)
    token_row = verification.stage_token(db, user.id, verification.EMAIL_VERIFICATION)
    record_audit(
        db,
        action="REGISTER",
        entity_type="USER",
        entity_id=user.id,
        actor=user,
        details=f"Self-registration as {user.role}",
        request=request,
    )
    # Before the commit: if the lookup fails, no account is left behind without its tokens.
    session_days = await refresh_days_for(db, user)
    await db.commit()

    # Only after the commit, and never able to fail the request.
    background.add_task(
        email_service.send_verification_email,
        user.email,
        user.name,
        token_row.code,
        token_row.token,
        payload.host,
        **site_context.brand_kwargs(brand),
    )
    if admin_notice is not None:
        kind, notice_club, link, event_name = admin_notice
        director_request_service.queue_admin_notice(
            background, kind, notice_club, person_name=user.name, person_email=user.email,
            link=link, event_name=event_name,
        )

    message = "User created successfully. "
    if user.is_minor:
        message += "Guardianship consent required. "
    if user.role == INSTRUCTOR:
        message += "Child protection certification required. "
    if director_request == "requested":
        message += "Your request to direct the club is waiting for the event's approval. "
    if director_request == "requested_club":
        message += "Your request to direct the club is waiting for your association's approval. "
    # Not somebody a club's own link has just made its director: nothing is pending for them.
    if user.role == CLUB_DIRECTOR and user.club_approval != CLUB_APPROVED:
        message += (
            "Your club is pending approval by your association. "
            if user.club_approval
            else "Create your club from your panel to request its approval. "
        )
    message += "Please check your email to verify your account."

    return RegisterResponse(
        id=str(user.id),
        email=user.email,
        name=user.name,
        role=user.role,
        status=user.status,
        message=message,
        organization_id=str(user.organization_id) if user.organization_id else None,
        club_approval=user.club_approval,
        membership=(
            RegisteredMembership(
                membership_id=str(membership.id),
                club_id=str(club.id),
                club_name=club.name,
                role=membership.role,
                status=membership.status,
            )
            if membership is not None
            else None
        ),
        join=(
            SignupJoinOut(
                club_id=str(planned_join.club_id),
                club_name=planned_join.club_name,
                status="AWAITING_VERIFICATION",
            )
            if planned_join is not None
            else None
        ),
        access_token=create_access_token(user.id, auth_time=started),
        refresh_token=create_refresh_token(
            user.id, auth_time=started, days=session_days,
            password=password_fingerprint(user.password_hash),
        ),
    )


@router.post("/login", response_model=LoginResponse)
@limiter.limit(settings.RATE_LIMIT_LOGIN)
async def login(request: Request, payload: LoginRequest, db: AsyncSession = Depends(get_db)):
    # Every attempt counts (race-free); the right password forgets them. Keyed by the address
    # typed, whether or not it is registered, so a 429 never tells which accounts exist. On the
    # event node (LOGIN_LOCKOUT_MODE=device) also per e-mail + device and per device.
    # Taken before the password hash is read: a reset that lands while this login is in
    # flight is then later than the session, and ends it.
    started = int(utcnow().timestamp())
    ip = client_ip(request)
    email = normalize_email(payload.email)
    login_attempt(email, ip)
    stmt = select(User).where(User.email == email)
    user = (await db.execute(stmt)).scalar_one_or_none()

    # Always run bcrypt, even for unknown emails, so timing reveals nothing.
    # The hash this login checks is the one its session is bound to: if a reset replaces it,
    # even in this same second, the session it opened with the old password ends.
    verified_hash = user.password_hash if user else None
    password_ok = await verify_password(payload.password, verified_hash)
    if user is None or not password_ok:
        login_failed(email, ip)
        device_tracker.record_login_failure(ip, email)
        if settings.login_lockout_by_device:
            # Event node: who tried which account from where (never the password typed).
            record_audit(
                db,
                action="AUTH_LOGIN_FAILED",
                entity_type="USER",
                entity_id=user.id if user else email,
                metadata={"email": email, "cuenta_existe": user is not None},
                request=request,
            )
            await db.commit()
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    login_succeeded(email, ip)

    if user.status != "ACTIVE":
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"Account is {user.status}")
    device_tracker.record_login_success(ip, email, user.name)

    if user.mfa_enabled:
        return LoginResponse(
            access_token="",
            refresh_token="",
            mfa_required=True,
            temp_token=create_temp_mfa_token(
                user.id, auth_time=started, password=password_fingerprint(verified_hash)
            ),
        )

    session_days = await refresh_days_for(db, user)
    user.last_login = utcnow()
    await db.commit()
    return LoginResponse(
        access_token=create_access_token(user.id, auth_time=started),
        refresh_token=create_refresh_token(
            user.id, auth_time=started, days=session_days,
            password=password_fingerprint(verified_hash),
        ),
        mfa_required=False,
        mfa_enrollment_required=mfa_service.enrollment_pending(user),
    )


@router.post("/refresh", response_model=RefreshResponse)
async def refresh(payload: RefreshRequest, db: AsyncSession = Depends(get_db)):
    claims = decode_claims(payload.refresh_token, TOKEN_REFRESH)
    if claims is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired refresh token")
    user = await load_user_by_subject(db, claims.get("sub"))
    if user is None or user.status != "ACTIVE":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "User not found or inactive")
    # The account may have been given an administration role since the token was issued, so
    # its age is checked against what is allowed now. A refresh token's `auth_time` is its
    # issue time (only a login mints one). Tokens from before that claim lasted 7 days.
    # A password reset ends the sessions opened before it: by the cut-off (to the second, and
    # all that judges a token from before the password claim) and, exactly, by the password
    # the session was opened with.
    # Access tokens are not checked: they live minutes.
    if predates_cutoff(claims, user.sessions_valid_after) or password_changed(
        claims, user.password_hash
    ):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired refresh token")
    issued = auth_time_of(claims)
    if issued and utcnow().timestamp() - issued > await refresh_days_for(db, user) * 86400:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired refresh token")
    # The new access token inherits the second factor of the session that
    # produced the refresh token; refreshing is not a way around the policy.
    return RefreshResponse(access_token=create_access_token(user.id, mfa=born_of_mfa(claims),
                                                           auth_time=auth_time_of(claims)))


@router.get("/me", response_model=MeResponse)
async def me(
    current_user: User = Depends(get_authenticated_user),
    db: AsyncSession = Depends(get_db),
):
    """Readable even by an account that still owes its second factor: the
    enrolment screen needs to know who is signed in. With the ministry context of the
    shell's selector (024: `ministries_available`, `active_ministry`, `clubs_available`)."""
    return await ministry_context.me_response(db, current_user)


# ----------------------------------------------------------------------------
# MFA
# ----------------------------------------------------------------------------
@router.post("/mfa/setup", response_model=MFASetupResponse)
async def mfa_setup(
    current_user: User = Depends(get_authenticated_user), db: AsyncSession = Depends(get_db)
):
    """Generate a TOTP secret. MFA only becomes active after /mfa/verify-setup."""
    if current_user.mfa_enabled:
        # Replacing a live secret with a bare access token would let a stolen
        # session take over the second factor.
        raise HTTPException(
            status.HTTP_409_CONFLICT, "MFA is already enabled. Disable it before a new setup."
        )
    secret = generate_mfa_secret()
    uri = totp_provisioning_uri(secret, current_user.email)
    qr_code_url = await anyio.to_thread.run_sync(qr_code_data_url, uri)

    current_user.mfa_secret = secret
    await db.commit()
    return MFASetupResponse(secret=secret, otpauth_uri=uri, qr_code_url=qr_code_url)


@router.post("/mfa/verify-setup", response_model=MFAEnrollResponse)
async def mfa_verify_setup(
    payload: MFACodeRequest,
    request: Request,
    current_user: User = Depends(get_authenticated_user),
    db: AsyncSession = Depends(get_db),
):
    if not current_user.mfa_secret or current_user.mfa_enabled:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "MFA not set up")
    if not verify_totp(current_user.mfa_secret, payload.totp_code):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid TOTP code")

    current_user.mfa_enabled = True
    # Shown once, here. Losing them costs a peer reset by another MASTER_GC.
    codes = await mfa_service.issue_recovery_codes(db, current_user)
    record_audit(
        db,
        action="MFA_ENABLE",
        entity_type="USER",
        entity_id=current_user.id,
        actor=current_user,
        request=request,
    )
    await db.commit()
    return MFAEnrollResponse(
        message="MFA enabled successfully",
        recovery_codes=codes,
        reauth_required=settings.MASTER_MFA_ENFORCED and mfa_service.mfa_required_for(current_user),
    )


@router.post("/mfa/recovery-codes", response_model=MFAEnrollResponse)
async def mfa_regenerate_recovery_codes(
    payload: MFACodeRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """A fresh set replaces the outstanding ones. The live TOTP code is proof
    that the authenticator is the one enrolled, not a stolen session."""
    if not current_user.mfa_enabled or not current_user.mfa_secret:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "MFA not enabled")
    if not verify_totp(current_user.mfa_secret, payload.totp_code):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid TOTP code")

    codes = await mfa_service.issue_recovery_codes(db, current_user)
    record_audit(
        db,
        action="MFA_RECOVERY_REGENERATE",
        entity_type="USER",
        entity_id=current_user.id,
        actor=current_user,
        request=request,
    )
    await db.commit()
    return MFAEnrollResponse(message="Códigos de recuperación regenerados", recovery_codes=codes)


@router.post("/mfa/verify", response_model=TokenPairResponse)
@limiter.limit(settings.RATE_LIMIT_LOGIN)
async def mfa_verify(
    request: Request,
    payload: MFAVerifyRequest,
    background: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """Second login step: exchange the temp token plus a TOTP code (or a
    recovery code) for real tokens carrying the `mfa` claim."""
    started = int(utcnow().timestamp())  # before reading the user, as in `login`
    claims = decode_claims(payload.temp_token, TOKEN_TEMP_MFA)
    if claims is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token")
    user = await load_user_by_subject(db, claims.get("sub"))
    if (
        user is None
        or user.status != "ACTIVE"
        or predates_cutoff(claims, user.sessions_valid_after)
        or password_changed(claims, user.password_hash)
    ):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired token")
    if not user.mfa_enabled or not user.mfa_secret:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "MFA not enabled")

    attempts_key = f"mfa:{user.id}"
    if code_attempts.is_locked(attempts_key):
        # SEC-09: the temp token is reusable for 5 minutes and the per-IP limit keys on a
        # client-supplied header, so the guesses are bounded per account.
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Demasiados códigos incorrectos. Vuelve a intentarlo dentro de una hora.",
        )
    if payload.recovery_code:
        used_recovery = await mfa_service.claim_recovery_code(db, user.id, payload.recovery_code)
        if not used_recovery:
            code_attempts.record_failure(attempts_key)
            # Same answer for a wrong, a spent and an unknown code.
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid TOTP code")
    else:
        used_recovery = False
        if not verify_totp(user.mfa_secret, payload.totp_code):
            code_attempts.record_failure(attempts_key)
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid TOTP code")

    code_attempts.reset(attempts_key)
    remaining = await mfa_service.count_unused_codes(db, user.id) if used_recovery else 0
    if used_recovery:
        record_audit(
            db,
            action="MFA_RECOVERY_USED",
            entity_type="USER",
            entity_id=user.id,
            actor=user,
            details=f"Recovery code used; {remaining} left",
            request=request,
        )
    # Before the commit: a failure here must not spend a recovery code.
    session_days = await refresh_days_for(db, user)
    user.last_login = utcnow()
    await db.commit()

    if used_recovery:
        # After the commit, and never able to fail the login.
        background.add_task(email_service.send_recovery_code_used_email, user.email, user.name)
    return TokenPairResponse(
        access_token=create_access_token(user.id, mfa=True, auth_time=started),
        refresh_token=create_refresh_token(
            user.id, mfa=True, auth_time=started, days=session_days,
            # The password the first step verified; a challenge from before the claim is
            # bound to today's.
            password=claims.get(PASSWORD_CLAIM) or password_fingerprint(user.password_hash),
        ),
    )


@router.post("/mfa/disable", response_model=MessageResponse)
async def mfa_disable(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if mfa_service.mfa_required_for(current_user):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, f"{current_user.role} role requires MFA enabled"
        )
    await mfa_service.clear_second_factor(db, current_user)
    record_audit(
        db,
        action="MFA_DISABLE",
        entity_type="USER",
        entity_id=current_user.id,
        actor=current_user,
        request=request,
    )
    await db.commit()
    return MessageResponse(message="MFA disabled successfully")


# ----------------------------------------------------------------------------
# Email verification
# ----------------------------------------------------------------------------
@router.post("/send-verification-email")
async def send_verification_email(
    request: Request,
    background: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if current_user.verification_status == "VERIFIED":
        return {"message": "Email already verified", "email": current_user.email}

    brand = await site_context.email_brand_for_request(request, db)
    await verification.invalidate_tokens(db, current_user.id, verification.EMAIL_VERIFICATION)
    token_row = verification.stage_token(db, current_user.id, verification.EMAIL_VERIFICATION)
    await db.commit()

    background.add_task(
        email_service.send_verification_email,
        current_user.email,
        current_user.name,
        token_row.code,
        token_row.token,
        **site_context.brand_kwargs(brand),
    )
    return {"message": "Verification email sent successfully", "email": current_user.email}


async def _mark_verified(db: AsyncSession, user_id: uuid.UUID) -> User | None:
    """Same transaction as the token claim. Deliberately does not touch
    `status`: verifying an email must not reactivate a suspended account."""
    user = await db.get(User, user_id)
    if user is not None:
        user.verification_status = "VERIFIED"
    return user


@router.post("/verify-email", response_model=VerifyEmailCodeResponse)
@limiter.limit("10/minute", key_func=account_or_ip)
async def verify_email_with_code(
    request: Request,
    payload: VerifyEmailCodeRequest,
    background: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    attempts_key = f"verify:{current_user.id}"
    claimed = await verification.claim_by_code(
        db, current_user.id, payload.code, verification.EMAIL_VERIFICATION
    )
    if claimed is None:
        if code_attempts.record_failure(attempts_key):
            await verification.invalidate_tokens(
                db, current_user.id, verification.EMAIL_VERIFICATION
            )
            await db.commit()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid or expired verification code")

    code_attempts.reset(attempts_key)
    brand = await site_context.email_brand_for_request(request, db)
    user = await _mark_verified(db, current_user.id)
    join = await join_intents.consume(db, background, user=user, request=request)
    await db.commit()

    background.add_task(
        email_service.send_welcome_email, current_user.email, current_user.name, current_user.role,
        **site_context.brand_kwargs(brand),
    )
    return VerifyEmailCodeResponse(
        message="Email verified successfully", status="VERIFIED", join=join
    )


async def _verify_email_by_token(
    token: str,
    background: BackgroundTasks,
    db: AsyncSession,
    brand: email_service.EmailBrand | None,
    request: Request,
) -> VerifyEmailLinkResponse:
    user_id = await verification.claim_by_token(db, token, verification.EMAIL_VERIFICATION)

    if user_id is None:
        # Idempotent for double clicks: an already-used token of a verified
        # user is a success, anything else is an error.
        stmt = (
            select(User)
            .join(EmailVerification, EmailVerification.user_id == User.id)
            .where(
                EmailVerification.token == token,
                EmailVerification.type == verification.EMAIL_VERIFICATION,
                EmailVerification.used.is_(True),
                User.verification_status == "VERIFIED",
            )
        )
        user = (await db.execute(stmt)).scalar_one_or_none()
        if user is not None:
            return VerifyEmailLinkResponse(
                message="Email already verified. You can now login.",
                email=user.email,
                already_verified=True,
            )
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "El link de verificación es inválido o ha expirado. Solicita uno nuevo.",
        )

    user = await _mark_verified(db, user_id)
    join = await join_intents.consume(db, background, user=user, request=request)
    await db.commit()

    background.add_task(
        email_service.send_welcome_email, user.email, user.name, user.role,
        **site_context.brand_kwargs(brand),
    )
    return VerifyEmailLinkResponse(
        message="Email verified successfully. You can now login.",
        email=user.email,
        already_verified=False,
        join=join,
    )


@router.post("/verify-email-link", response_model=VerifyEmailLinkResponse)
async def verify_email_link_post(
    request: Request,
    payload: VerifyEmailTokenRequest,
    background: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """
    The emailed link opens the front end, which posts the token here. The
    token is a secret, so it is only accepted in a JSON body, never in a URL
    (URLs end up in access logs, browser history and Referer headers).
    """
    brand = await site_context.email_brand_for_request(request, db)
    return await _verify_email_by_token(payload.token, background, db, brand, request)


# ----------------------------------------------------------------------------
# Password reset
# ----------------------------------------------------------------------------
async def _process_forgot_password(
    email: str, host: str | None = None, site: site_context.SiteBrand | None = None
) -> None:
    """
    Runs after the response has been sent, so the response time is identical
    whether or not the account exists. Own session, one transaction. That is also
    why whether this account may get the club's link is decided here.
    """
    try:
        async with SessionLocal() as db:
            user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
            if user is None:
                return
            brand = await site_context.brand_for_account(db, site, user)
            await verification.invalidate_tokens(db, user.id, verification.PASSWORD_RESET)
            token_row = verification.stage_token(db, user.id, verification.PASSWORD_RESET)
            await db.commit()
        code_attempts.reset(f"reset:{user.id}")
        await email_service.send_password_reset_email(
            user.email, user.name, token_row.code, token_row.token, host,
            **site_context.brand_kwargs(brand),
        )
    except Exception:
        logger.exception("forgot-password processing failed")


@router.post("/forgot-password", response_model=MessageResponse)
@limiter.limit(settings.RATE_LIMIT_FORGOT_PASSWORD)
async def forgot_password(
    request: Request, payload: ForgotPasswordRequest, background: BackgroundTasks
):
    FORGOT_PASSWORD_ACCOUNT_LIMIT.hit(payload.email)
    # This depends on the site, never on the account: reading it here tells nothing.
    async with SessionLocal() as db:
        site = await site_context.site_brand_for_request(request, db)
    background.add_task(
        _process_forgot_password, payload.email.strip().lower(), payload.host, site
    )
    return MessageResponse(message=FORGOT_PASSWORD_MESSAGE)


@router.post("/reset-password", response_model=MessageResponse)
@limiter.limit(settings.RATE_LIMIT_RESET_PASSWORD)
async def reset_password(
    request: Request, payload: ResetPasswordRequest, db: AsyncSession = Depends(get_db)
):
    # Policy first: a weak password must not burn the one-time token.
    validate_password_strength(payload.new_password)

    if payload.token:
        user_id = await verification.claim_by_token(db, payload.token, verification.PASSWORD_RESET)
    else:
        stmt = select(User.id).where(User.email == payload.email.strip().lower())
        known_user_id = (await db.execute(stmt)).scalar_one_or_none()
        user_id = None
        if known_user_id is not None:
            user_id = await verification.claim_by_code(
                db, known_user_id, payload.code, verification.PASSWORD_RESET
            )
            if user_id is None and code_attempts.record_failure(f"reset:{known_user_id}"):
                # Too many wrong guesses: the outstanding code dies.
                await verification.invalidate_tokens(
                    db, known_user_id, verification.PASSWORD_RESET
                )
                await db.commit()

    user = await db.get(User, user_id) if user_id else None
    if user is None:
        await db.rollback()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, INVALID_RESET_MESSAGE)

    user.password_hash = await hash_password(payload.new_password)
    # Whole seconds, like `auth_time`: logging in within this same second must still work.
    user.sessions_valid_after = utcnow().replace(microsecond=0)
    await verification.invalidate_tokens(db, user.id, verification.PASSWORD_RESET)
    record_audit(
        db,
        action="PASSWORD_RESET",
        entity_type="USER",
        entity_id=user.id,
        actor=user,
        request=request,
    )
    await db.commit()
    code_attempts.reset(f"reset:{user.id}")

    return MessageResponse(
        message="Password reset successfully. You can now login with your new password."
    )
