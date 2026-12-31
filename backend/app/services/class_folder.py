"""Carpeta de la clase: what the PDF of a class enrollment says, and its photos.

`load_folder` applies the permission and gathers the data; `build_folder` draws it
(app/services/class_folder_pdf.py) and stores nothing: these are answers and photos of minors.

The server is one small process, so one folder is drawn at a time, no database connection is
held meanwhile, and each photo is read, shrunk and embedded before the next one is asked for.
"""
import asyncio
import logging
import time
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from io import BytesIO
from pathlib import PurePosixPath
from typing import Callable

from fastapi import HTTPException, status
from PIL import Image, ImageOps
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ClubMembership, ClubUnit, Evidence, RequirementProgress, User
from app.rate_limit import FOLDER_PDF_LIMIT
from app.schemas.portfolio import EnrollmentDetail, RequirementOut
from app.security import utcnow
from app.services import evidence_albums, memberships, portfolio, private_storage
from app.services.locales import SOURCE_LOCALE
from app.text import slugify

logger = logging.getLogger(__name__)

PHOTO_MAX_PX = 1000
PHOTO_JPEG_QUALITY = 72
# By the size in the header, before decoding: what adds at most about 100 MB to the process.
# A JPEG counts whole, although most are decoded at a fraction: the decoder of a progressive one,
# or of one with a scan per colour, holds every coefficient. The web sends 2000 px at most.
JPEG_MAX_PIXELS = 12_200_000
CMYK_MAX_PIXELS = 9_000_000
PNG_MAX_PIXELS = 6_000_000
WEBP_MAX_PIXELS = 4_200_000
# The decoder goes over the whole photo once per scan, however small the file. A progressive JPEG
# has 10, or 18 in CMYK; the rest is room for what the count takes for a scan (`shrink_photo`),
# such as those of the thumbnail a camera leaves inside.
JPEG_MAX_SCANS = 40
# Pillow keeps an object per metadata segment (APP0 to APP15, and comments) while it opens the
# file: ten megabytes of empty ones took 290 MB. A camera writes a few dozen at most, but the
# count is blind (`shrink_photo`), and the bytes of a profile, a thumbnail or a clip hold one of
# these 17 pairs by chance every 4 KB: 2 000 leaves room for some 7 MB of them.
JPEG_SEGMENTS = tuple(bytes((0xFF, marker)) for marker in (*range(0xE0, 0xF0), 0xFE))
JPEG_MAX_SEGMENTS = 2000
MAX_PHOTOS = 200
PHOTOS_PER_REQUIREMENT = 6
# For all the photos of a folder together, from the first one.
PHOTO_BUDGET_SECONDS = 45.0
# For the photos embedded in a folder together, already shrunk; the last one may cross it.
# ReportLab holds about four copies of them while it saves: 24 MB of photos add about 100 MB.
PHOTO_BUDGET_BYTES = 24_000_000

# 404: the enrollment is in an honor.
FOLDER_NOT_AVAILABLE = "folder_not_available"

LANGUAGES = ("es", "en", "pt")

# 503: another folder is being drawn.
FOLDER_BUSY = "folder_busy"
TURN_WAIT_SECONDS = 20.0
BUSY_RETRY_SECONDS = 30

_one_at_a_time = asyncio.Semaphore(1)
# Who is waiting for a folder, or having it drawn.
_under_way: set[uuid.UUID] = set()


# ----------------------------------------------------------------------------
# Data
# ----------------------------------------------------------------------------
@dataclass(frozen=True)
class FolderPhoto:
    storage_key: str
    caption: str | None
    taken_on: date | None
    place: str | None


@dataclass(frozen=True)
class FolderRequirement:
    label: str
    description: str
    status: str
    signed_by: str | None
    signed_on: date | None
    note: str | None
    # Only while it is INCOMPLETE.
    review_note: str | None
    # (approved, asked for)
    hours: tuple[float, float] | None
    # The name of the honor or class that completed it.
    satisfied_by: str | None
    completed_via: str | None
    photos: tuple[FolderPhoto, ...]
    # The caption of each PDF; empty without one.
    documents: tuple[str, ...]


@dataclass(frozen=True)
class FolderSection:
    # Empty for the requirements outside every section.
    name: str
    requirements: tuple[FolderRequirement, ...]


@dataclass(frozen=True)
class FolderData:
    language: str
    club: str | None
    member: str
    class_name: str
    # The slug of the ministry.
    ministry: str | None
    unit: str | None
    started_on: date
    complete: int
    total: int
    invested_on: date | None
    generated_on: date
    sections: tuple[FolderSection, ...]
    with_photos: bool


def label_language(locale: str | None, enrollment_locale: str) -> str:
    """The language of the folder's own labels; the texts of the class keep the enrollment's."""
    language = (locale or enrollment_locale).lower().split("-")[0]
    return language if language in LANGUAGES else SOURCE_LOCALE


async def load_folder(
    db: AsyncSession, actor: User, enrollment_id: uuid.UUID, *, locale: str | None, photos: bool
) -> FolderData:
    """What the folder says, for whoever may read the enrollment (403/404 of `get_detail`)."""
    detail = await portfolio.get_detail(db, actor, enrollment_id)
    if detail.program is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, FOLDER_NOT_AVAILABLE)

    images: dict[int, list[FolderPhoto]] = {}
    documents: dict[int, list[str]] = {}
    for position, evidence in await _evidence(db, enrollment_id):
        if evidence.kind == "pdf":
            documents.setdefault(position, []).append(evidence.caption or "")
        else:
            images.setdefault(position, []).append(
                FolderPhoto(evidence.storage_key, evidence.caption, evidence.taken_on, evidence.place)
            )
    requirements = {
        r.position: _requirement(r, images.get(r.position, []), documents.get(r.position, []))
        for r in detail.requirements
    }
    return FolderData(
        language=label_language(locale, detail.locale),
        club=detail.club.name if detail.club else None,
        member=detail.user.name,
        class_name=detail.program.name,
        ministry=detail.program.ministry,
        unit=await _unit_name(db, detail),
        started_on=detail.started_at.date(),
        complete=detail.counters.complete,
        total=detail.counters.total,
        invested_on=_invested_on(detail),
        generated_on=utcnow().date(),
        sections=_sections(detail, requirements),
        with_photos=photos,
    )


async def _evidence(db: AsyncSession, enrollment_id: uuid.UUID) -> list[tuple[int, Evidence]]:
    """What the album shows, by requirement and then oldest first."""
    stmt = (
        select(RequirementProgress.requirement_position, Evidence)
        .join(RequirementProgress, RequirementProgress.id == Evidence.progress_id)
        .where(RequirementProgress.enrollment_id == enrollment_id, *evidence_albums._shown_evidence())
        .order_by(RequirementProgress.requirement_position, Evidence.created_at, Evidence.id)
    )
    return [(position, evidence) for position, evidence in await db.execute(stmt)]


async def _unit_name(db: AsyncSession, detail: EnrollmentDetail) -> str | None:
    """The member's unit of today, when it is one of the folder's club."""
    if detail.club is None:
        return None
    return await db.scalar(
        select(ClubUnit.name)
        .join(ClubMembership, ClubMembership.unit_id == ClubUnit.id)
        .where(
            ClubMembership.user_id == uuid.UUID(detail.user.id),
            ClubMembership.status == memberships.ACTIVE,
            ClubUnit.club_id == uuid.UUID(detail.club.id),
        )
    )


def _day(moment: datetime | None) -> date | None:
    return moment.date() if moment else None


def _invested_on(detail: EnrollmentDetail) -> date | None:
    """The date on the certificate: whoever invests may register it days later."""
    return detail.certificate.issued_date if detail.certificate else _day(detail.certified_at)


def _requirement(
    r: RequirementOut, photos: list[FolderPhoto], documents: list[str]
) -> FolderRequirement:
    complete = r.status == portfolio.COMPLETE
    return FolderRequirement(
        label=r.label or str(r.position),
        description=r.description or "",
        status=r.status,
        signed_by=r.reviewed_by.name if complete and r.reviewed_by else None,
        signed_on=_day(r.reviewed_at) if complete else None,
        note=r.member_note,
        review_note=r.review_note if r.status == portfolio.INCOMPLETE else None,
        hours=(r.quantity.approved, r.quantity.target) if r.quantity else None,
        satisfied_by=r.satisfied_by.name if r.satisfied_by else None,
        completed_via=r.completed_via,
        photos=tuple(photos),
        documents=tuple(documents),
    )


def _sections(
    detail: EnrollmentDetail, requirements: dict[int, FolderRequirement]
) -> tuple[FolderSection, ...]:
    """The sections of the card. A requirement the class no longer lists goes at the end: it
    counts in the progress, and it may hold an answer."""
    listed = [(section.name, section.positions) for section in detail.sections or []]
    known = {position for _, positions in listed for position in positions}
    rest = [position for position in requirements if position not in known]
    if rest:
        listed.append(("", rest))
    return tuple(
        FolderSection(name, tuple(requirements[position] for position in positions))
        for name, positions in listed
    )


# ----------------------------------------------------------------------------
# Photos
# ----------------------------------------------------------------------------
def _max_pixels(image: Image.Image) -> int:
    if image.mode == "CMYK":
        return CMYK_MAX_PIXELS
    # Some phones write their JPEG as an MPO, which is what is left.
    return {"PNG": PNG_MAX_PIXELS, "WEBP": WEBP_MAX_PIXELS}.get(image.format, JPEG_MAX_PIXELS)


def shrink_photo(raw: bytes) -> bytes:
    """`raw` upright, on white, at most PHOTO_MAX_PX on its longest side, as a JPEG without any
    metadata. ValueError when it is not an image or is too large to decode here."""
    try:
        # Counted blindly, on purpose: no scan or segment starts without its two bytes, so this
        # may count too many and never too few, and there is no structure to read otherwise than
        # the decoder. The data of a scan never holds them: there a 0xFF is followed by a zero or
        # a restart. Only in a JPEG (what Pillow takes for one): elsewhere the pairs mean nothing.
        if raw.startswith(b"\xff\xd8\xff"):
            if raw.count(b"\xff\xda") > JPEG_MAX_SCANS:
                raise ValueError("the photo has too many scans")
            if sum(raw.count(pair) for pair in JPEG_SEGMENTS) > JPEG_MAX_SEGMENTS:
                raise ValueError("the photo has too many segments")
        with Image.open(BytesIO(raw), formats=("JPEG", "PNG", "WEBP")) as image:
            if image.width * image.height > _max_pixels(image):
                raise ValueError("the photo is too large")
            # Faster for a JPEG; the others ignore it.
            image.draft("RGB", (PHOTO_MAX_PX, PHOTO_MAX_PX))
            mode = "RGBA" if image.has_transparency_data else "RGB"
            photo = image if image.mode == mode else image.convert(mode)
            photo.thumbnail((PHOTO_MAX_PX, PHOTO_MAX_PX))
            photo = ImageOps.exif_transpose(photo)
        # A new image, so nothing of the original's metadata reaches the PDF.
        flat = Image.new("RGB", photo.size, "white")
        flat.paste(photo, mask=photo if photo.mode == "RGBA" else None)
        out = BytesIO()
        flat.save(out, "JPEG", quality=PHOTO_JPEG_QUALITY)
        return out.getvalue()
    except Exception as exc:  # Pillow raises almost anything on a broken file
        raise ValueError("the photo cannot be read") from exc


class PhotoReader:
    """The photos of ONE folder, one at a time, ready to embed."""

    def __init__(
        self,
        read: Callable[[str, int, float], bytes] = private_storage.get_object,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._read = read
        self._clock = clock
        self._asked = 0
        self._given = 0
        self._started: float | None = None

    @property
    def _seconds_left(self) -> float:
        spent = self._clock() - self._started if self._started is not None else 0.0
        return PHOTO_BUDGET_SECONDS - spent

    @property
    def exhausted(self) -> bool:
        """No more photos for this folder: too many, too heavy together, or too long."""
        return (
            self._asked >= MAX_PHOTOS
            or self._given >= PHOTO_BUDGET_BYTES
            or self._seconds_left <= 0
        )

    def __call__(self, key: str) -> bytes | None:
        """Blocking. None when the photo could not be read."""
        if self._started is None:
            self._started = self._clock()
        self._asked += 1
        try:
            raw = self._read(key, private_storage.MAX_IMAGE_SIZE_BYTES, self._seconds_left)
            photo = shrink_photo(raw)
        except (private_storage.PrivateStorageError, private_storage.PrivateStorageNotConfigured, ValueError) as exc:
            # The evidence alone: the rest of the key names the member's account.
            logger.warning("class folder: evidence %s left out: %s", PurePosixPath(key).stem, exc)
            return None
        self._given += len(photo)
        return photo


# ----------------------------------------------------------------------------
# The PDF
# ----------------------------------------------------------------------------
def _busy() -> HTTPException:
    return HTTPException(
        status.HTTP_503_SERVICE_UNAVAILABLE, FOLDER_BUSY, headers={"Retry-After": str(BUSY_RETRY_SECONDS)}
    )


async def build_folder(db: AsyncSession, user_id: uuid.UUID, data: FolderData) -> bytes:
    """The PDF, for `user_id`. Ends the transaction of `db`: its connection goes back before the
    wait. 503 when the turn does not come, or this person already has a folder under way; 429
    past their hourly limit, which counts only the folders that are drawn."""
    from app.services import class_folder_pdf  # it draws the dataclasses of this module

    await db.rollback()
    if user_id in _under_way:
        raise _busy()
    _under_way.add(user_id)
    try:
        # Nobody waits for a turn they may not use. One folder at a time per person: what is
        # free now is still free when the turn comes.
        FOLDER_PDF_LIMIT.check(user_id)
        try:
            await asyncio.wait_for(_one_at_a_time.acquire(), TURN_WAIT_SECONDS)
        except TimeoutError:
            raise _busy() from None
        try:
            FOLDER_PDF_LIMIT.hit(user_id)
            return await asyncio.to_thread(class_folder_pdf.render_folder_pdf, data, PhotoReader())
        finally:
            _one_at_a_time.release()
    finally:
        _under_way.discard(user_id)


def folder_filename(data: FolderData) -> str:
    return f"carpeta-{slugify(data.class_name, 'clase')}-{slugify(data.member, 'miembro')}.pdf"
