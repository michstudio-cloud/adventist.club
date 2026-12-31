"""Carpeta de la clase: what the PDF of a class enrollment says, and its photos.

`load_folder` applies the permission and gathers the data; `build_folder` draws it
(app/services/class_folder_pdf.py) and stores nothing: these are answers and photos of minors.

The server is one small process, so one folder is drawn at a time, no database connection is
held meanwhile, and each photo is read, shrunk and embedded before the next one is asked for.
The bytes of a photo are never opened here: that is done by a process apart, with limits of its
own (`PhotoWorker`, app/services/photo_worker.py).
"""
import asyncio
import logging
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path, PurePosixPath
from typing import Callable, Sequence

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ClubMembership, ClubUnit, Evidence, RequirementProgress, User
from app.rate_limit import FOLDER_PDF_LIMIT
from app.schemas.portfolio import EnrollmentDetail, RequirementOut
from app.security import utcnow
from app.services import evidence_albums, memberships, photo_worker, portfolio, private_storage
from app.services.locales import SOURCE_LOCALE
from app.text import slugify

logger = logging.getLogger(__name__)

MAX_PHOTOS = 200
PHOTOS_PER_REQUIREMENT = 6
# For all the photos of a folder together, from the first one.
PHOTO_BUDGET_SECONDS = 45.0
# For one photo inside its process, start included: what is left of the folder's seconds, up to
# PHOTO_SECONDS (a third of them: the slowest photo that fits takes half a second), and never
# less than PHOTO_LAST_SECONDS for one that has already been read.
PHOTO_SECONDS = 15.0
PHOTO_LAST_SECONDS = 3.0
# A photo of 1000 x 1000 as a JPEG weighs a few hundred KB.
PHOTO_MAX_BYTES = 3_000_000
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
# `-s`, `-B`: no packages of the user, nothing written to the disk.
WORKER_COMMAND = (sys.executable, "-s", "-B", "-m", photo_worker.__name__)
# The folder that holds the package `app`.
WORKER_FOLDER = Path(photo_worker.__file__).resolve().parents[2]
# Everything it is given: the server's own variables hold its secrets.
WORKER_ENV = {"LC_ALL": "C.UTF-8"}


class PhotoWorker:
    """`photo_worker.shrink_photo` in a process of its own: one at most, started when a photo
    needs it and replaced after any failure. Used from one thread; `cancel` from any."""

    def __init__(self, command: Sequence[str] = WORKER_COMMAND):
        self._command = command
        self._process: subprocess.Popen | None = None
        self._cancelled = False

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def shrink(self, raw: bytes, seconds: float) -> bytes:
        """Blocking, for `seconds` at most. ValueError when there is no photo to show."""
        late = threading.Event()
        timer = None
        try:
            process = self._running()

            def stop() -> None:
                late.set()
                process.kill()

            # Whatever this thread is waiting for in the pipes ends with the process.
            timer = threading.Timer(seconds, stop)
            timer.daemon = True
            timer.start()
            photo = self._ask(process, raw)
        except (OSError, ValueError) as exc:
            self.close()
            if self._cancelled:
                raise ValueError("the folder was cancelled") from exc
            if late.is_set():
                raise ValueError("the photo took too long") from exc
            raise ValueError(str(exc)) from exc
        except BaseException:
            self.close()
            raise
        finally:
            if timer is not None:
                timer.cancel()
        # The time ran out just after the answer: the next photo needs another process.
        timer.join()
        if late.is_set():
            self.close()
        return photo

    def _running(self) -> subprocess.Popen:
        if self._process is None:
            self._process = subprocess.Popen(
                self._command, cwd=WORKER_FOLDER, env=WORKER_ENV,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            )
        if self._cancelled:         # looked at once it is where `cancel` finds it
            raise ValueError("the folder was cancelled")
        return self._process

    def _ask(self, process: subprocess.Popen, raw: bytes) -> bytes:
        try:
            process.stdin.write(photo_worker.LENGTH.pack(len(raw)))
            process.stdin.write(raw)
            process.stdin.flush()
        except BrokenPipeError:
            pass                    # it ended: there is no answer to read either
        head = process.stdout.read(photo_worker.REPLY.size)
        if len(head) == photo_worker.REPLY.size:
            status, size = photo_worker.REPLY.unpack(head)
            if size > PHOTO_MAX_BYTES:
                raise ValueError("the photo's process gave a wrong answer")
            body = process.stdout.read(size)
            if len(body) == size:
                if status == photo_worker.OK:
                    return body
                raise ValueError(f"the photo cannot be read ({body[:40].decode('ascii', 'replace')})")
        raise ValueError(f"the photo's process ended ({process.wait()})")

    def cancel(self) -> None:
        """Ends the process without waiting for it, and there is no other after it. Whoever is in
        `shrink` gets its ValueError; `close` is still theirs to call."""
        self._cancelled = True
        if (process := self._process) is not None:
            process.kill()

    def close(self) -> None:
        """Ends the process, if there is one, and collects it."""
        process, self._process = self._process, None
        if process is None:
            return
        process.kill()
        for pipe in (process.stdin, process.stdout):
            try:
                pipe.close()
            except OSError:         # what was left to write has nobody to read it
                pass
        process.wait()


class PhotoReader:
    """The photos of ONE folder, one at a time, ready to embed. `close` it when it is done."""

    def __init__(
        self,
        read: Callable[[str, int, float], bytes] = private_storage.get_object,
        clock: Callable[[], float] = time.monotonic,
        worker: PhotoWorker | None = None,
    ):
        self._read = read
        self._clock = clock
        self._worker = worker or PhotoWorker()
        self._asked = 0
        self._given = 0
        self._started: float | None = None

    @property
    def _seconds_left(self) -> float:
        spent = self._clock() - self._started if self._started is not None else 0.0
        return PHOTO_BUDGET_SECONDS - spent

    @property
    def exhausted(self) -> bool:
        """No more photos for this folder: too many, too heavy together, too long, or nobody
        waits for it."""
        return (
            self._worker.cancelled
            or self._asked >= MAX_PHOTOS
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
            seconds = min(PHOTO_SECONDS, max(PHOTO_LAST_SECONDS, self._seconds_left))
            photo = self._worker.shrink(raw, seconds)
        except (private_storage.PrivateStorageError, private_storage.PrivateStorageNotConfigured, ValueError) as exc:
            # The evidence alone: the rest of the key names the member's account.
            logger.warning("class folder: evidence %s left out: %s", PurePosixPath(key).stem, exc)
            return None
        self._given += len(photo)
        return photo

    def cancel(self) -> None:
        """From any thread: no more photos."""
        self._worker.cancel()

    def close(self) -> None:
        self._worker.close()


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
            photos = PhotoReader()
            drawing = asyncio.ensure_future(
                asyncio.to_thread(class_folder_pdf.render_folder_pdf, data, photos)
            )
        except BaseException:
            _one_at_a_time.release()
            raise
    except BaseException:
        _under_way.discard(user_id)
        raise

    # The turn is the thread's: it goes on for a moment when the request is cancelled, and until
    # then its photos may have a process.
    def free(_: asyncio.Future) -> None:
        _one_at_a_time.release()
        _under_way.discard(user_id)

    drawing.add_done_callback(free)
    try:
        return await asyncio.shield(drawing)
    except asyncio.CancelledError:
        photos.cancel()
        raise


def folder_filename(data: FolderData) -> str:
    return f"carpeta-{slugify(data.class_name, 'clase')}-{slugify(data.member, 'miembro')}.pdf"
