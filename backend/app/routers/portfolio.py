"""Portfolio (Bloque A): enrollment, progress per requirement, private evidence, review and
the certificate linked to the account. Everything requires a session.

Thin on purpose: validate, call app/services/portfolio.py, serialise. Rules, state
transitions, permissions and audit rows all live in the service.
"""
import uuid
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.deps import get_current_user
from app.models import User
from app.rate_limit import FOLDER_PDF_LIMIT
from app.schemas.portfolio import (
    CertificateIssue,
    CertificateOut,
    CertificateRevokeIn,
    EnrollmentCreate,
    EnrollmentDetail,
    EnrollmentStatus,
    EnrollmentSummary,
    EvidenceAlbum,
    EvidenceCreate,
    EvidenceFolder,
    EvidenceItem,
    EvidenceOut,
    EvidenceUpload,
    PortfolioOut,
    QueueReady,
    QueueRequirement,
    QueueStatus,
    RequirementUpdate,
    ReviewIn,
    SignedUrl,
)
from app.services import certificate_revocation, class_folder, evidence_albums, notifications, portfolio
from app.services.locales import LOCALE_PATTERN

router = APIRouter(prefix="/api/v1/portfolio", tags=["portfolio"])


# ----------------------------------------------------------------------------
# Enrollments
# ----------------------------------------------------------------------------
@router.post("/enrollments", response_model=EnrollmentDetail, status_code=status.HTTP_201_CREATED)
async def enroll(
    payload: EnrollmentCreate,
    request: Request,
    response: Response,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Start an honor. Idempotent: 201 the first time, 200 with the same enrollment afterwards."""
    detail, created = await portfolio.enroll(db, current_user, payload, request)
    if not created:
        response.status_code = status.HTTP_200_OK
    return detail


@router.get("/enrollments", response_model=list[EnrollmentSummary])
async def my_enrollments(
    status_filter: EnrollmentStatus | None = Query(None, alias="status"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Mine, with counters. Withdrawn ones only when asked for (`?status=WITHDRAWN`)."""
    return await portfolio.list_enrollments(db, current_user, status_filter)


@router.get("/enrollments/{enrollment_id}", response_model=EnrollmentDetail)
async def get_enrollment(
    enrollment_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await portfolio.get_detail(db, current_user, enrollment_id)


@router.get(
    "/enrollments/{enrollment_id}/folder.pdf",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}}},
)
async def class_folder_pdf(
    enrollment_id: uuid.UUID,
    locale: str | None = Query(None, pattern=LOCALE_PATTERN, max_length=35),
    photos: bool = True,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """The whole folder of a class, to print. For whoever may read the enrollment; drawn on every
    request and stored nowhere. `photos=0`: the photos are counted, not included."""
    folder = await class_folder.load_folder(db, current_user, enrollment_id, locale=locale, photos=photos)
    # After the refusals: a 403 or a 404 costs nobody a download.
    FOLDER_PDF_LIMIT.hit(current_user.id)
    body = await class_folder.build_folder(db, folder)
    return Response(body, media_type="application/pdf", headers={
        "Cache-Control": "no-store",
        "Content-Disposition": f'attachment; filename="{class_folder.folder_filename(folder)}"',
    })


@router.delete("/enrollments/{enrollment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def withdraw(
    enrollment_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await portfolio.withdraw(db, current_user, enrollment_id, request)


@router.put("/enrollments/{enrollment_id}/requirements/{position}", response_model=EnrollmentDetail)
async def update_requirement(
    enrollment_id: uuid.UUID,
    position: int,
    payload: RequirementUpdate,
    request: Request,
    background: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    detail = await portfolio.update_requirement(
        db, current_user, enrollment_id, position, payload, request
    )
    if payload.status == "SUBMITTED" and payload.honor_enrollment_id is None:
        # «Avisos»: the club's reviewers hear that the queue has work — in the inbox always,
        # by e-mail at most once per club every 12 hours. Staged AFTER the submission's own
        # commit, so a mail outage can never undo it.
        await notifications.queue_pending_reviews(db, background, enrollment_id=enrollment_id)
        await db.commit()
    return detail


# ----------------------------------------------------------------------------
# Evidence: the file goes browser -> private bucket, never through this API
# ----------------------------------------------------------------------------
@router.post(
    "/enrollments/{enrollment_id}/requirements/{position}/evidences",
    response_model=EvidenceUpload,
    status_code=status.HTTP_201_CREATED,
)
async def add_evidence(
    enrollment_id: uuid.UUID,
    position: int,
    payload: EvidenceCreate,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Step 1 of 3. Step 2: PUT the file to `upload.url` with `upload.headers`. Step 3: `/complete`."""
    return await portfolio.add_evidence(db, current_user, enrollment_id, position, payload, request)


@router.post("/evidences/{evidence_id}/complete", response_model=EvidenceOut)
async def complete_evidence(
    evidence_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await portfolio.complete_evidence(db, current_user, evidence_id, request)


@router.get("/evidences/{evidence_id}/url", response_model=SignedUrl)
async def evidence_url(
    evidence_id: uuid.UUID,
    response: Response,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    response.headers["Cache-Control"] = "no-store"  # a signed URL is a credential
    return await portfolio.evidence_url(db, current_user, evidence_id)


@router.get("/enrollments/{enrollment_id}/evidence", response_model=list[EvidenceItem])
async def enrollment_evidence(
    enrollment_id: uuid.UUID,
    response: Response,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Every photo and PDF of one enrollment, by requirement, each with a 15-minute URL."""
    response.headers["Cache-Control"] = "no-store"  # signed URLs are credentials
    return await evidence_albums.enrollment_evidence(db, current_user, enrollment_id)


# In this order: without `kind` only the second model fits, and the answer is the one of always.
@router.get("/albums", response_model=list[EvidenceFolder] | list[EvidenceAlbum])
async def evidence_album_list(
    response: Response,
    user_id: uuid.UUID | None = Query(None),
    include: Literal["classes"] | None = Query(None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Álbum de evidencias: one folder per honor in progress or earned, newest activity
    first; with `include=classes`, one per class too. Another person's only under the
    portfolio's rule, and 404 (never 403) otherwise."""
    response.headers["Cache-Control"] = "no-store"
    return await evidence_albums.albums_of(
        db, current_user, user_id, classes=include == "classes"
    )


@router.delete("/evidences/{evidence_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_evidence(
    evidence_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await portfolio.remove_evidence(db, current_user, evidence_id, request)


# ----------------------------------------------------------------------------
# Review and certificate
# ----------------------------------------------------------------------------
@router.get("/review/queue", response_model=list[QueueRequirement] | list[QueueReady])
async def review_queue(
    queue_status: QueueStatus = Query("SUBMITTED", alias="status"),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """SUBMITTED: requirements waiting for a verdict. READY: enrollments waiting for a certificate."""
    return await portfolio.review_queue(db, current_user, queue_status, limit, offset)


@router.post("/enrollments/{enrollment_id}/requirements/{position}/review", response_model=EnrollmentDetail)
async def review_requirement(
    enrollment_id: uuid.UUID,
    position: int,
    payload: ReviewIn,
    request: Request,
    background: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    detail = await portfolio.review_requirement(
        db, current_user, enrollment_id, position, payload, request
    )
    # Bloque E, E9: the progress e-mail block A left to E. It is staged and
    # queued AFTER the verdict's own commit, so a mail outage can never undo a
    # verdict; the logic of block A does not change at all.
    await notifications.queue_review_outcome(
        db, background, enrollment_id=enrollment_id, verdict=payload.verdict, note=payload.note
    )
    await db.commit()
    return detail


@router.post(
    "/enrollments/{enrollment_id}/certificate",
    response_model=CertificateOut,
    status_code=status.HTTP_201_CREATED,
)
async def issue_certificate(
    enrollment_id: uuid.UUID,
    payload: CertificateIssue,
    request: Request,
    background: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    certificate = await portfolio.issue(db, current_user, enrollment_id, payload, request)
    # E9: the member, and the guardians of a minor, hear about this one.
    await notifications.queue_certificate_issued(db, background, enrollment_id=enrollment_id)
    await db.commit()
    return certificate


# ----------------------------------------------------------------------------
# A person's portfolio
# ----------------------------------------------------------------------------
@router.get("/me", response_model=PortfolioOut)
async def my_portfolio(
    current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    return await portfolio.portfolio_of(db, current_user, current_user.id)


@router.get("/users/{user_id}", response_model=PortfolioOut)
async def user_portfolio(
    user_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await portfolio.portfolio_of(db, current_user, user_id)


# ----------------------------------------------------------------------------
# Bloque D · I7 — Annulling a certificate (spec §5.5)
# ----------------------------------------------------------------------------
@router.post("/certificates/{certificate_id}/revoke", response_model=CertificateOut)
async def revoke_certificate(
    certificate_id: uuid.UUID,
    payload: CertificateRevokeIn,
    request: Request,
    background: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """MASTER_GC or the association in scope, always with a reason. Never a delete: the
    certificate keeps its folio and its hash, and stops verifying as valid."""
    return await certificate_revocation.revoke(
        db, current_user, certificate_id, payload, request, background
    )
