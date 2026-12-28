"""Auth request/response schemas."""
import uuid
from datetime import date
from typing import Literal

from pydantic import (
    AliasChoices,
    BaseModel,
    EmailStr,
    Field,
    field_validator,
    model_validator,
)

from app.schemas.membership import RequestedPost
from app.schemas.org import ClubSignup

RoleName = Literal[
    "MASTER_GC",
    "ADMIN_DIVISION",
    "ADMIN_UNION",
    "ADMIN_ASSOCIATION",
    "COORDINATOR_ZONE",
    "CLUB_DIRECTOR",
    "CLUB_SECRETARY",
    "INSTRUCTOR",
    "COUNSELOR",
    "STUDENT",
    "PARENT_GUARDIAN",
]


# Which of the platform's sites an emailed link (reset, verification) opens on. A name, never a URL:
# the API maps it to an origin it already knows (`email_service.link_origin`). Sessions are per
# host, so someone using events.adventist.club must come back there, not to conquistadores.app.
LinkHost = Literal["main", "events"]


class EventDirectorRequest(BaseModel):
    """«Mi club ya está en el evento»: the club's registration in an open event."""
    registration_id: uuid.UUID


class ClubDirectorRequest(BaseModel):
    """«Pedir ser director de este club»: an existing active club of the chosen association."""
    club_id: uuid.UUID


class SignupJoin(BaseModel):
    """The club one wants to enter. It becomes a join request once the e-mail is verified."""
    club_id: uuid.UUID
    # A slug. No pattern, so that an odd value answers with `ministry_not_in_club`.
    ministry: str | None = Field(default=None, max_length=60)
    post: RequestedPost | None = None
    message: str | None = Field(default=None, max_length=500)

    model_config = {"extra": "forbid"}

    @field_validator("message")
    @classmethod
    def _trimmed(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = " ".join(value.split())
        return value or None


class SignupJoinOut(BaseModel):
    club_id: str
    club_name: str
    status: Literal["AWAITING_VERIFICATION"]


class JoinOutcome(BaseModel):
    """What became of the sign-up intent when the e-mail was verified."""

    club_id: str
    club_name: str
    membership_id: str | None
    status: Literal["PENDING_CONSENT", "PENDING_APPROVAL", "FAILED"]
    # Why there is no request; null when there is one.
    reason: (
        Literal[
            "club_closed",
            "club_not_found",
            "too_many_requests",
            "recent_rejection",
            "already_member",
            "other",
        ]
        | None
    ) = None


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(max_length=256)
    name: str = Field(min_length=1, max_length=180)
    role: RoleName = "STUDENT"
    # `org_node_id` is the legacy field name; both are accepted.
    organization_id: uuid.UUID | None = Field(
        default=None, validation_alias=AliasChoices("organization_id", "org_node_id")
    )
    is_minor: bool = False
    birth_date: date | None = None
    # CLUB_DIRECTOR only: the club to open, created `pending` in the same transaction.
    club: ClubSignup | None = None
    # Arriving from an invitation link: the account and the membership are
    # created in ONE transaction, and the invitation fixes the role.
    invitation_token: str | None = Field(default=None, min_length=10, max_length=512)
    # A minor joining with an invitation: where to ask for the authorization.
    guardian_email: EmailStr | None = None
    # Instead of opening a new club: ask to be the director of a club already in an
    # open event. The account is created now; the event's administration approves it.
    event_director_request: EventDirectorRequest | None = None
    club_director_request: ClubDirectorRequest | None = None
    # The club the person wants to enter (STUDENT or INSTRUCTOR, with none of the above).
    # It needs `birth_date`.
    join: SignupJoin | None = None
    # The site the verification link opens on (default: the member app).
    host: LinkHost | None = None


class RegisteredMembership(BaseModel):
    """Present when the account was created from an invitation, so the client
    knows whether the person is in the club or still waiting for something."""

    membership_id: str
    club_id: str
    club_name: str
    role: str
    status: str


class RegisterResponse(BaseModel):
    id: str
    email: str
    name: str
    role: str
    status: str
    message: str
    organization_id: str | None = None
    club_approval: str | None = None
    membership: RegisteredMembership | None = None
    join: SignupJoinOut | None = None
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(max_length=256)


class LoginResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    mfa_required: bool = False
    temp_token: str | None = None
    # The role obliges a second factor and this account has not enrolled yet.
    # Advisory while `MASTER_MFA_ENFORCED` is off, a hard block once it is on.
    mfa_enrollment_required: bool = False


class RefreshRequest(BaseModel):
    refresh_token: str


class RefreshResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class MFASetupResponse(BaseModel):
    secret: str
    otpauth_uri: str
    qr_code_url: str


class MFACodeRequest(BaseModel):
    totp_code: str = Field(min_length=6, max_length=10)


class MFAVerifyRequest(BaseModel):
    """Second login step: exactly one of `totp_code` or `recovery_code`."""

    temp_token: str
    totp_code: str | None = Field(default=None, min_length=6, max_length=10)
    recovery_code: str | None = Field(default=None, min_length=10, max_length=20)

    @model_validator(mode="after")
    def _one_factor(self):
        if bool(self.totp_code) == bool(self.recovery_code):
            raise ValueError("Provide either `totp_code` or `recovery_code`")
        return self


class MFAEnrollResponse(BaseModel):
    """Answer to verify-setup and to recovery-codes: the codes travel once."""

    message: str
    recovery_codes: list[str]
    # True when the current token will stop working because the policy now
    # demands a session born of the second factor.
    reauth_required: bool = False


class MFAResetRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=1000)


class TokenPairResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class VerifyEmailCodeRequest(BaseModel):
    code: str = Field(min_length=6, max_length=6)


class VerifyEmailTokenRequest(BaseModel):
    token: str = Field(min_length=10, max_length=512)


class VerifyEmailCodeResponse(BaseModel):
    message: str
    status: str
    join: JoinOutcome | None = None


class VerifyEmailLinkResponse(BaseModel):
    message: str
    email: str
    already_verified: bool
    join: JoinOutcome | None = None


class ForgotPasswordRequest(BaseModel):
    email: EmailStr
    # The site the reset link opens on (default: the member app).
    host: LinkHost | None = None


class ResetPasswordRequest(BaseModel):
    """Either {token, new_password} or {email, code, new_password}."""

    token: str | None = Field(default=None, max_length=512)
    email: EmailStr | None = None
    code: str | None = Field(default=None, min_length=6, max_length=6)
    new_password: str = Field(max_length=256)

    @model_validator(mode="after")
    def _one_credential(self):
        has_token = bool(self.token)
        has_code = bool(self.email and self.code)
        if has_token == has_code:
            raise ValueError("Provide either `token` or both `email` and `code`")
        return self


class MessageResponse(BaseModel):
    message: str
