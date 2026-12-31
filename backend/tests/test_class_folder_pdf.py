"""Carpeta de la clase — the whole folder as one PDF (D2, D7, D8)."""
import asyncio
import logging
import random
import re
import struct
import threading
import time
import uuid
import zlib
from datetime import date
from io import BytesIO

import pytest
from PIL import Image, ImageFile
from pypdf import PdfReader

from app.config import settings
from app.db import engine
from app.security import utcnow
from app.services import class_folder, class_folder_pdf, photo_worker, private_storage
from app.services.class_folder import (
    FolderData,
    FolderPhoto,
    FolderRequirement,
    FolderSection,
    PhotoReader,
    folder_filename,
)
from app.services.class_folder_pdf import render_folder_pdf
from app.services.photo_worker import shrink_photo
from tests.conftest import module_factory, requires_db
from tests.folder_helpers import (  # noqa: F401 (folder_r2: fixture)
    ENROLLMENTS,
    add_photo,
    class_world,
    enroll_class,
    folder_r2,
    jpeg,
)
from tests.join_helpers import execute
from tests.test_club_classes import _program
from tests.test_portfolio import _add_evidence, _enroll, _honor, _review, _submit
from tests.test_rate_limit import limits_on  # noqa: F401 (fixture)

factory = module_factory("folderpdf")


def _png(width: int, height: int, mode: str = "RGB", color=0) -> bytes:
    out = BytesIO()
    Image.new(mode, (width, height), color).save(out, "PNG")
    return out.getvalue()


def _flat(value: str) -> str:
    return " ".join(value.split())


def _read(body: bytes) -> tuple[str, list]:
    pages = PdfReader(BytesIO(body)).pages
    return "\n".join(p.extract_text() for p in pages), [i for p in pages for i in p.images]


def _pdf(response) -> tuple[str, list]:
    assert response.status_code == 200, response.text
    return _read(response.content)


async def _folder(client, viewer, enrollment_id, **params):
    return await client.get(f"{ENROLLMENTS}/{enrollment_id}/folder.pdf", params=params,
                            headers=viewer["headers"] if viewer else None)


def _assert_busy(response) -> None:
    assert (response.status_code, response.json()["detail"]) == (503, "folder_busy")
    assert int(response.headers["Retry-After"]) > 0


# ----------------------------------------------------------------------------
# Pieces, without a database
# ----------------------------------------------------------------------------
def _requirement(**fields) -> FolderRequirement:
    return FolderRequirement(**{
        "label": "1.1", "description": "Hacer una fogata", "status": "COMPLETE", "signed_by": "Consejera",
        "signed_on": date(2026, 3, 2), "note": None, "review_note": None, "hours": None, "satisfied_by": None,
        "completed_via": "REVIEW", "photos": (), "documents": (), **fields,
    })


def _data(*requirements: FolderRequirement, **fields) -> FolderData:
    return FolderData(**{
        "language": "es", "club": "Club Central", "member": "Miembro de Prueba", "class_name": "Amigo",
        "ministry": "pathfinders", "unit": "Halcones", "started_on": date(2026, 1, 15), "complete": 1,
        "total": 1, "invested_on": None, "generated_on": date(2026, 12, 30),
        "sections": (FolderSection("Naturaleza", requirements or (_requirement(),)),), "with_photos": True,
        **fields,
    })


def _photos(count: int) -> tuple[FolderPhoto, ...]:
    return tuple(FolderPhoto(str(n), None, None, None) for n in range(count))


def _reader() -> PhotoReader:
    """A different photo for every key: one drawn twice is stored once in a PDF."""
    return PhotoReader(read=lambda key, limit, seconds: jpeg(400 + len(key) + ord(key[0]), 300))


def test_shrink_photo():
    small = Image.open(BytesIO(shrink_photo(jpeg(4000, 3000))))
    assert (small.format, small.mode, small.size) == ("JPEG", "RGB", (1000, 750))
    for raw in (b"not an image", _png(6000, 5000)):     # 30 MP, and PNG has no cheap draft
        with pytest.raises(ValueError):
            shrink_photo(raw)


def _scans(width: int, height: int) -> bytes:
    """A baseline JPEG of one grey with a scan per colour, as no `progressive` flag tells."""
    def segment(marker: int, body: bytes) -> bytes:
        return b"\xff" + bytes([marker]) + struct.pack(">H", len(body) + 2) + body

    frame = struct.pack(">BHHB", 8, height, width, 3) + b"".join(bytes([c, 0x11, 0]) for c in (1, 2, 3))
    out = b"\xff\xd8" + segment(0xDB, b"\0" + b"\1" * 64) + segment(0xC0, frame)
    for table in (0x00, 0x10):                           # one code, the bit 0: nothing but zeros
        out += segment(0xC4, bytes([table, 1, *[0] * 15, 0]))
    blocks = -(-width // 8) * -(-height // 8)
    for colour in (1, 2, 3):
        out += segment(0xDA, bytes([1, colour, 0, 0, 63, 0])) + bytes(-(-blocks * 2 // 8))
    return out + b"\xff\xd9"


def _saved(kind: str, mode: str = "RGB", **options):
    def build(width: int, height: int) -> bytes:
        out = BytesIO()
        Image.new(mode, (width, height)).save(out, kind, **options)
        return out.getvalue()
    return build


@pytest.mark.parametrize("build, too_large", [
    pytest.param(_saved("WEBP", "RGBA"), (2100, 2001), id="webp"),
    pytest.param(_saved("PNG", "RGBA"), (3000, 2001), id="png-alpha"),
    pytest.param(_saved("JPEG", progressive=True), (4100, 3000), id="jpeg-progressive"),
    pytest.param(_saved("JPEG"), (4100, 3000), id="jpeg-baseline"),
    pytest.param(_scans, (4100, 3000), id="jpeg-baseline-scans"),
    pytest.param(_saved("JPEG", "CMYK"), (3100, 3000), id="jpeg-cmyk"),
])
def test_each_format_has_its_limit(monkeypatch, build, too_large):
    decoded = []
    load = ImageFile.ImageFile.load
    monkeypatch.setattr(ImageFile.ImageFile, "load", lambda self: decoded.append(1) or load(self))
    with pytest.raises(ValueError) as refused:
        shrink_photo(build(*too_large))
    assert str(refused.value.__cause__) == "the photo is too large" and decoded == []
    small = Image.open(BytesIO(shrink_photo(build(2000, 2000))))
    assert small.size == (1000, 1000) and decoded


def _with_scans(scans: int) -> bytes:
    """A progressive JPEG of Pillow (10 scans) with its last scan repeated up to `scans`."""
    photo = _saved("JPEG", progressive=True)(400, 300)
    last = photo[photo.rindex(b"\xff\xda"):-2]
    return photo[:-2] + last * (scans - 10) + b"\xff\xd9"


@pytest.fixture
def decoded(monkeypatch) -> list:
    """One entry per image that Pillow decodes."""
    calls = []
    load = ImageFile.ImageFile.load
    monkeypatch.setattr(ImageFile.ImageFile, "load", lambda self: calls.append(1) or load(self))
    return calls


def _refused(raw: bytes, decoded: list, why: str) -> bool:
    with pytest.raises(ValueError) as refused:
        shrink_photo(raw)
    return str(refused.value.__cause__) == why and decoded == []


def _refused_for_its_scans(raw: bytes, decoded: list) -> bool:
    return _refused(raw, decoded, "the photo has too many scans")


def test_a_jpeg_of_many_scans_is_not_decoded(decoded):
    """Each scan goes over the whole photo again: a small file could take minutes."""
    for scans in (photo_worker.JPEG_MAX_SCANS + 1, 5000):
        assert _refused_for_its_scans(_with_scans(scans), decoded)
    for scans in (10, photo_worker.JPEG_MAX_SCANS):
        assert Image.open(BytesIO(shrink_photo(_with_scans(scans)))).size == (400, 300)


def test_a_photo_with_a_thumbnail_inside_is_accepted():
    thumbnail = _saved("JPEG", progressive=True)(160, 120)
    exif = b"Exif\x00\x00II*\x00\x08\x00\x00\x00" + struct.pack(
        "<HHHIIHHIIHHIII", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0) + thumbnail
    raw = _saved("JPEG", progressive=True, exif=exif)(400, 300)
    assert raw.count(b"\xff\xda") == 20
    assert Image.open(BytesIO(shrink_photo(raw))).size == (400, 300)


@pytest.mark.parametrize("marker", [0xE0, 0xE5, 0xEF, 0xFE])
def test_a_jpeg_of_many_segments_is_not_opened(monkeypatch, decoded, marker):
    """Pillow keeps an object per APPn or comment segment while it opens the file, before its
    pixels can be looked at."""
    photo = _saved("JPEG")(400, 300)
    room = photo_worker.JPEG_MAX_SEGMENTS - photo.count(b"\xff\xe0")
    empty = b"\xff" + bytes([marker]) + b"\x00\x02"
    assert Image.open(BytesIO(shrink_photo(photo[:2] + empty * room + photo[2:]))).size == (400, 300)
    decoded.clear()
    opened = []
    monkeypatch.setattr(photo_worker.Image, "open", lambda *args, **kwargs: opened.append(1))
    for segments in (room + 1, 50_000):
        raw = photo[:2] + empty * segments + photo[2:]
        assert _refused(raw, decoded, "the photo has too many segments") and opened == []


def test_a_camera_photo_with_its_metadata_is_accepted():
    """EXIF, and a profile of half a megabyte, where the pairs also appear by chance."""
    exif = Image.Exif()
    exif[0x010F], exif[0x0112] = "Camera", 6
    raw = _saved("JPEG", exif=exif, icc_profile=random.Random(7).randbytes(500_000))(400, 200)
    assert sum(raw.count(pair) for pair in photo_worker.JPEG_SEGMENTS) > 50
    assert Image.open(BytesIO(shrink_photo(raw))).size == (200, 400)


def test_the_pairs_mean_nothing_outside_a_jpeg():
    """Compressed data holds any two bytes: a PNG is not counted."""
    raw = _png(40, 30)
    chunk = b"teSt" + b"\xff\xda" * 100 + b"\xff\xe1" * 5000
    raw = raw[:33] + struct.pack(">I", len(chunk) - 4) + chunk + struct.pack(">I", zlib.crc32(chunk)) + raw[33:]
    assert Image.open(BytesIO(shrink_photo(raw))).size == (40, 30)


def test_a_run_of_fill_bytes_is_quick(decoded):
    """Eight megabytes of 0xFF and a zero, which a search from marker to marker reads for ever:
    hours, against a fraction of a second. The limits only tell those two apart."""
    photo, run = _saved("JPEG")(400, 300), b"\xff" * 8_000_000 + b"\x00"
    started = time.perf_counter()
    assert _refused_for_its_scans(photo[:2] + run + b"\xff\xda" * 41, decoded)
    assert time.perf_counter() - started < 10
    started = time.perf_counter()
    assert shrink_photo(photo[:-2] + run + photo[-2:])   # inside the scan: a photo like any other
    assert time.perf_counter() - started < 20


def test_scans_cannot_hide_behind_a_false_marker(decoded):
    """A restart interval, and in the data of a scan a reserved marker with a length of 65535."""
    photo = _with_scans(photo_worker.JPEG_MAX_SCANS + 1)
    first = photo.index(b"\xff\xda")
    data = first + 2 + int.from_bytes(photo[first + 2:first + 4], "big")
    hidden = photo[:first] + b"\xff\xdd\x00\x04\x00\x01" + photo[first:data] + b"\xff\x02\xff\xff" + photo[data:]
    assert _refused_for_its_scans(hidden, decoded)


def test_shrink_photo_turns_and_flattens():
    out, exif = BytesIO(), Image.Exif()
    exif[0x0112] = 6                                     # the phone was held upright
    Image.new("RGB", (400, 200)).save(out, "JPEG", exif=exif, comment=b"private")
    upright = Image.open(BytesIO(shrink_photo(out.getvalue())))
    assert upright.size == (200, 400)
    assert not upright.getexif() and "comment" not in upright.info
    clear = Image.open(BytesIO(shrink_photo(_png(20, 20, "RGBA", (0, 0, 0, 0)))))
    assert min(clear.getpixel((10, 10))) > 250


def test_the_reader_stops_at_its_budget():
    now = [0.0]
    reader = PhotoReader(read=lambda key, limit, seconds: jpeg(40, 30), clock=lambda: now[0])
    assert reader("a") and not reader.exhausted
    now[0] = 45.1
    assert reader.exhausted


def test_the_reader_stops_at_200_and_survives_failures():
    def broken(key, limit, seconds):
        raise private_storage.PrivateStorageError("down")
    reader = PhotoReader(read=broken, clock=lambda: 0.0)
    assert [reader(str(n)) for n in range(200)] == [None] * 200 and reader.exhausted


def test_the_reader_gives_what_is_left_of_its_budget():
    now, given = [100.0], []

    def slow(key, limit, seconds):
        given.append(seconds)
        now[0] += 30
        return jpeg(40, 30)

    reader = PhotoReader(read=slow, clock=lambda: now[0])
    assert reader("a") and reader("b") and reader.exhausted
    assert given == [45.0, 15.0]


def test_the_photos_of_a_folder_have_a_size_limit():
    """ReportLab holds about four copies of them while it saves."""
    noise = Image.effect_noise((1000, 750), 80).convert("RGB")
    out = BytesIO()
    noise.save(out, "JPEG", quality=72)
    size = len(shrink_photo(out.getvalue()))
    reader = PhotoReader(read=lambda key, limit, seconds: out.getvalue())
    photos = 2 * class_folder.PHOTO_BUDGET_BYTES // size
    assert photos < class_folder.MAX_PHOTOS                # it is the size that stops it
    each = class_folder.PHOTOS_PER_REQUIREMENT
    body = render_folder_pdf(_data(*[_requirement(photos=_photos(each))] * -(-photos // each)), reader)
    fit = -(-class_folder.PHOTO_BUDGET_BYTES // size)      # the last one may cross the line
    pages = PdfReader(BytesIO(body)).pages
    assert sum(len(page.images.keys()) for page in pages) == fit
    assert class_folder.PHOTO_BUDGET_BYTES <= len(body) < class_folder.PHOTO_BUDGET_BYTES + 1_000_000
    text = "\n".join(page.extract_text() for page in pages)
    counted = [int(n) for n in re.findall(r"(\d+) (?:más|fotos?) en la plataforma", text)]
    assert fit + sum(counted) == -(-photos // each) * each


def test_a_photo_that_failed_takes_no_room(monkeypatch):
    monkeypatch.setattr(class_folder, "PHOTO_BUDGET_BYTES", 1)
    bodies = iter((b"not an image", jpeg(40, 30)))
    reader = PhotoReader(read=lambda key, limit, seconds: next(bodies))
    assert reader("a") is None and not reader.exhausted
    assert reader("b") and reader.exhausted


def test_a_failure_does_not_log_whose_photo_it_is(caplog):
    user, enrollment, evidence = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    reader = PhotoReader(read=lambda key, limit, seconds: b"not an image")
    with caplog.at_level(logging.WARNING):
        assert reader(private_storage.build_key(user, enrollment, evidence, "image/jpeg")) is None
    assert str(evidence) in caplog.text
    assert str(user) not in caplog.text and str(enrollment) not in caplog.text


def test_past_the_budget_the_photos_are_counted():
    now = [0.0]

    def slow(key, limit, seconds):
        now[0] += 30
        return jpeg(40 + int(key), 30)

    reader = PhotoReader(read=slow, clock=lambda: now[0])
    body = render_folder_pdf(_data(_requirement(photos=_photos(5)), _requirement(photos=_photos(2))), reader)
    text, images = _read(body)
    assert len(images) == 2 and "3 más en la plataforma" in text and "2 fotos en la plataforma" in text


def test_only_so_many_photos_per_requirement():
    shown = class_folder.PHOTOS_PER_REQUIREMENT
    text, images = _read(render_folder_pdf(_data(_requirement(photos=_photos(shown + 1))), _reader()))
    assert len(images) == shown and "1 más en la plataforma" in text


@pytest.mark.parametrize("fonts", ["bundled", "helvetica"])
def test_long_answers_and_emojis(monkeypatch, fonts):
    if fonts == "helvetica":
        monkeypatch.setattr(class_folder_pdf, "sheet_fonts", lambda: ("Helvetica", "Helvetica-Bold"))
    note = "Fuimos al río 😀 y volvimos\n" + " ".join(f"p{n}" for n in range(400))
    body = render_folder_pdf(_data(_requirement(note=note, description="Contar el paseo 👨‍👩‍👧")), _reader())
    text, _ = _read(body)
    assert len(PdfReader(BytesIO(body)).pages) > 1
    words = set(text.split())
    assert [n for n in range(400) if f"p{n}" not in words] == []
    assert "Fuimos al río" in text and "y volvimos" in text and "Contar el paseo" in text
    for wrong in ("■", "\x00", "😀", "\u200d"):
        assert wrong not in text


@pytest.mark.parametrize("language, title, line", [
    ("es", "Respuesta", "La respuesta está en la plataforma"),
    ("en", "Answer", "The answer is on the platform"),
    ("pt", "Resposta", "A resposta está na plataforma"),
])
def test_an_answer_of_emojis_is_not_lost(language, title, line):
    text, _ = _read(render_folder_pdf(_data(_requirement(note="😀🎉"), language=language), _reader()))
    assert title in text.splitlines() and line in text
    text, _ = _read(render_folder_pdf(_data(_requirement(note=" \n "), language=language), _reader()))
    assert title not in text.splitlines()


@pytest.mark.parametrize("language, title, line", [
    ("es", "Observación", "La observación está en la plataforma"),
    ("en", "Remark", "The remark is on the platform"),
    ("pt", "Observação", "A observação está na plataforma"),
])
def test_a_remark_of_emojis_is_not_lost(language, title, line):
    r = _requirement(status="INCOMPLETE", signed_by=None, signed_on=None, review_note="👀")
    text, _ = _read(render_folder_pdf(_data(r, language=language), _reader()))
    assert title in text.splitlines() and line in text


async def test_whoever_leaves_the_queue_frees_everything(monkeypatch):
    class Session:
        async def rollback(self):
            pass

    monkeypatch.setattr(class_folder_pdf, "render_folder_pdf", lambda data, photos: b"%PDF-")
    monkeypatch.setattr(class_folder, "TURN_WAIT_SECONDS", 5)
    person, other = uuid.uuid4(), uuid.uuid4()
    async with class_folder._one_at_a_time:
        waiting = asyncio.create_task(class_folder.build_folder(Session(), person, _data()))
        while person not in class_folder._under_way:
            await asyncio.sleep(0)
        assert not waiting.done()      # the turn is taken: it can only be waiting for it
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        assert class_folder._under_way == set()
    for user_id in (person, other):
        assert await class_folder.build_folder(Session(), user_id, _data()) == b"%PDF-"
    assert not class_folder._one_at_a_time.locked()


def test_an_answer_keeps_its_lines():
    text, _ = _read(render_folder_pdf(_data(_requirement(note="uno\ndos\n\n\n\n\ntres")), _reader()))
    lines = [line.strip() for line in text.splitlines()]
    assert {"uno", "dos", "tres"} <= set(lines)


def test_a_word_without_end_is_quick():
    """2 000 letters without a space, in every requirement of a class: a fraction of a second, and
    over ten when each line is cut letter by letter."""
    started = time.perf_counter()
    text, _ = _read(render_folder_pdf(_data(*[_requirement(note="ja" * 1000)] * 24), _reader()))
    assert text.replace("\n", "").count("ja") >= 24 * 990
    assert time.perf_counter() - started < 10


def test_nothing_leaves_the_page():
    """No line, title or photo row crosses the margins, and no page ends in a section title."""
    long = "palabra " * 60
    sections = tuple(
        FolderSection(f"Título {n}", tuple(
            _requirement(note=long * (k + 1), photos=(FolderPhoto("k", long, date(2026, 5, 1), "Cola"),) * 4)
            for k in range(3)))
        for n in range(6))
    pages = PdfReader(BytesIO(render_folder_pdf(_data(sections=sections), _reader()))).pages
    titles = 0
    for number, page in enumerate(pages, 1):
        assert (float(page.mediabox.width), float(page.mediabox.height)) == (612, 792)
        spots = []
        page.extract_text(visitor_text=lambda t, cm, tm, f, s: t.strip() and spots.append((tm[5], t.strip())))
        assert f"{number} / {len(pages)}" in [t for _, t in spots]
        content = [(y, t) for y, t in spots if y > class_folder_pdf.FOOTER_RULE]
        assert all(y >= class_folder_pdf.CONTENT_BOTTOM for y, _ in content)
        assert not min(content)[1].startswith("Título")
        titles += sum(t.startswith("Título") for _, t in content)
    assert titles == 6


def test_labels_in_three_languages():
    texts = {}
    for language, status, progress in (("es", "Completo", "1 de 1"), ("en", "Complete", "1 of 1"),
                                       ("pt", "Completo", "1 de 1")):
        texts[language], _ = _read(render_folder_pdf(_data(language=language), _reader()))
        assert status in texts[language] and progress in texts[language]
    assert "Conquistadores" in texts["es"] and "Pathfinders" in texts["en"] and "Desbravadores" in texts["pt"]
    keys = {language: set(labels) for language, labels in class_folder_pdf.LABELS.items()}
    assert keys["es"] == keys["en"] == keys["pt"]


@pytest.mark.parametrize("locale, enrolled, language", [
    ("fr", "en", "es"), ("en-US", "es", "en"), ("pt-BR", "es", "pt"), (None, "pt", "pt"), (None, "fr", "es"),
])
def test_the_language_of_the_labels(locale, enrolled, language):
    assert class_folder.label_language(locale, enrolled) == language


def test_the_file_name():
    assert folder_filename(_data(class_name="Guía Mayor", member="Ñandú Pérez")) == "carpeta-guia-mayor-nandu-perez.pdf"
    assert folder_filename(_data(class_name="友", member="😀")) == "carpeta-clase-miembro.pdf"


# ----------------------------------------------------------------------------
# The endpoint
# ----------------------------------------------------------------------------
@requires_db
async def test_the_folder_carries_answer_photo_and_signature(client, factory, folder_r2):  # noqa: F811
    w = await class_world(factory, "content")
    card = await enroll_class(client, w["a1"], w["program"])
    await add_photo(client, folder_r2, w["a1"], card["id"], 1, jpeg(1600, 1200), caption="La fogata", place="Cola")
    await _add_evidence(client, folder_r2, w["a1"], card["id"], 1, content_type="application/pdf", caption="Permiso")
    await _submit(client, w["a1"], card["id"], 1, member_note="Aprendí tres nudos")
    await _review(client, w["cou_a"], card["id"], 1)
    await _submit(client, w["a1"], card["id"], 2, member_note="Otra")
    await _review(client, w["cou_a"], card["id"], 2, "INCOMPLETE", "Falta la fecha")
    response = await _folder(client, w["a1"], card["id"])
    text, images = _pdf(response)
    for expected in ("Aprendí tres nudos", "La fogata", "Cola", "Permiso", "Falta la fecha", "1 de 4", "Requisito 1",
                     "Sección a", "Sección b", "adventist.club"):
        assert expected in text, expected
    for name in ("content-a1", "content-clase", "content-ua", "content-cou_a", "content-club"):
        assert factory.name(name) in _flat(text), name
    assert [image.image.size for image in images] == [(1000, 750)] and len(folder_r2.reads) == 1
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["cache-control"] == "no-store"
    assert re.fullmatch(r'attachment; filename="carpeta-[a-z0-9-]+\.pdf"', response.headers["content-disposition"])


@requires_db
async def test_who_downloads_the_folder(client, factory, folder_r2):  # noqa: F811
    w = await class_world(factory, "who")
    card = await enroll_class(client, w["a1"], w["program"])
    await add_photo(client, folder_r2, w["a1"], card["id"], 1, jpeg(40, 30))
    for key in ("a2", "waiting", "cou_p", "sec_a", "x1"):
        assert (await _folder(client, w[key], card["id"])).status_code == 403, key
    assert (await _folder(client, None, card["id"])).status_code == 401
    assert folder_r2.reads == []
    for key in ("a1", "guardian", "cou_a", "ins_a", "dir_a", "director", "admin"):
        assert (await _folder(client, w[key], card["id"])).status_code == 200, key


@requires_db
async def test_an_honor_has_no_folder(client, factory, folder_r2):  # noqa: F811
    w = await class_world(factory, "honor")
    honor = await _enroll(client, w["a1"], await _honor(factory, "nudos"))
    mine = await _folder(client, w["a1"], honor["id"])
    assert (mine.status_code, mine.json()["detail"]) == (404, "folder_not_available")
    assert (await _folder(client, w["x1"], honor["id"])).status_code == 403
    nowhere = await _folder(client, w["a1"], uuid.uuid4())
    assert (nowhere.status_code, nowhere.json()["detail"]) == (404, "Inscripción no encontrada")


@requires_db
async def test_without_photos(client, factory, folder_r2):  # noqa: F811
    w = await class_world(factory, "nophotos")
    card = await enroll_class(client, w["a1"], w["program"])
    await add_photo(client, folder_r2, w["a1"], card["id"], 1, jpeg(40, 30))
    text, images = _pdf(await _folder(client, w["a1"], card["id"], photos=0))
    assert folder_r2.reads == [] and images == [] and "1 foto en la plataforma" in text


@requires_db
async def test_a_removed_photo_is_not_in_the_folder(client, factory, folder_r2):  # noqa: F811
    w = await class_world(factory, "removed")
    card = await enroll_class(client, w["a1"], w["program"])
    photo = await add_photo(client, folder_r2, w["a1"], card["id"], 1, jpeg(40, 30))
    gone = await client.delete(f"/api/v1/portfolio/evidences/{photo['id']}", headers=w["a1"]["headers"])
    assert gone.status_code == 204
    _, images = _pdf(await _folder(client, w["a1"], card["id"]))
    assert images == [] and folder_r2.reads == []


@requires_db
async def test_a_failed_photo_leaves_a_placeholder(client, factory, folder_r2, monkeypatch):  # noqa: F811
    w = await class_world(factory, "failed")
    card = await enroll_class(client, w["a1"], w["program"])
    await add_photo(client, folder_r2, w["a1"], card["id"], 1, jpeg(400, 300))
    lost = await add_photo(client, folder_r2, w["a1"], card["id"], 1, jpeg(40, 30))
    del folder_r2.bodies[lost["key"]]
    await add_photo(client, folder_r2, w["a1"], card["id"], 1, b"not an image")
    text, images = _pdf(await _folder(client, w["a1"], card["id"]))
    assert len(images) == 1 and text.count("No se pudo cargar la foto") == 2
    monkeypatch.setattr(settings, "R2_PRIVATE_BUCKET_NAME", None)
    text, images = _pdf(await _folder(client, w["a1"], card["id"]))
    assert images == [] and text.count("No se pudo cargar la foto") == 3


@requires_db
async def test_hours_and_linked_requirements(client, factory, folder_r2):  # noqa: F811
    w = await class_world(factory, "hours")
    program = await _program(factory, "horas", hours_positions=(1,), ministry="adventurers")
    card = await enroll_class(client, w["a1"], program)
    await execute(
        "INSERT INTO activity_logs (user_id, category, quantity, performed_on, description, status,"
        " decided_by_id, decided_at) VALUES (:u, 'SERVICE', 3, :day, 'Limpieza', 'APPROVED', :d, now())",
        u=uuid.UUID(w["a1"]["id"]), day=utcnow().date(), d=uuid.UUID(w["dir_a"]["id"]))
    honor = await _honor(factory, "estrellas")
    earned = await _enroll(client, w["a1"], honor)
    await execute("UPDATE honor_enrollments SET status = 'CERTIFIED', certified_at = now() WHERE id = :e",
                  e=uuid.UUID(earned["id"]))
    await execute(
        "UPDATE requirement_progress SET status = 'COMPLETE', completed_via = 'HONOR',"
        " satisfied_by_enrollment_id = :s WHERE enrollment_id = :e AND requirement_position = 2",
        s=uuid.UUID(earned["id"]), e=uuid.UUID(card["id"]))
    text, _ = _pdf(await _folder(client, w["a1"], card["id"]))
    assert "3 / 5" in text and honor["name"] in _flat(text)


@requires_db
async def test_the_unit_of_another_club_is_not_named(client, factory, folder_r2):  # noqa: F811
    """A frozen folder keeps its club; the member's unit of today may be elsewhere."""
    w = await class_world(factory, "moved")
    card = await enroll_class(client, w["a1"], w["program"])
    await execute(
        "UPDATE honor_enrollments SET status = 'CERTIFIED', certified_at = now(),"
        " club_id = (SELECT club_id FROM club_memberships WHERE id = :m) WHERE id = :e",
        m=uuid.UUID(w["x1"]["membership_id"]), e=uuid.UUID(card["id"]))
    text, _ = _pdf(await _folder(client, w["a1"], card["id"]))
    assert factory.name("moved-other") in _flat(text) and factory.name("moved-ua") not in _flat(text)
    assert "Investidura" in text


@requires_db
async def test_the_database_is_free_while_the_folder_is_drawn(client, factory, folder_r2, monkeypatch):  # noqa: F811
    w = await class_world(factory, "free")
    card = await enroll_class(client, w["a1"], w["program"])
    held = []

    def draw(data, photos):
        held.append(engine.pool.checkedout())
        return b"%PDF-"

    monkeypatch.setattr(class_folder_pdf, "render_folder_pdf", draw)
    assert (await _folder(client, w["a1"], card["id"])).content == b"%PDF-"
    assert held == [0]


@requires_db
async def test_one_folder_at_a_time(client, factory, folder_r2, monkeypatch):  # noqa: F811
    w = await class_world(factory, "one")
    card = await enroll_class(client, w["a1"], w["program"])
    lock, inside, most = threading.Lock(), [0], [0]

    def draw(data, photos):
        with lock:
            inside[0] += 1
            most[0] = max(most[0], inside[0])
        threading.Event().wait(timeout=0.05)
        with lock:
            inside[0] -= 1
        return b"%PDF-"

    monkeypatch.setattr(class_folder_pdf, "render_folder_pdf", draw)
    answers = await asyncio.gather(*(_folder(client, w[key], card["id"]) for key in ("a1", "guardian")))
    assert [a.status_code for a in answers] == [200, 200] and most == [1]


@requires_db
async def test_the_wait_for_a_turn_ends(client, factory, folder_r2, monkeypatch, limits_on):  # noqa: F811
    w = await class_world(factory, "turn")
    card = await enroll_class(client, w["a1"], w["program"])
    monkeypatch.setattr(class_folder_pdf, "render_folder_pdf", lambda data, photos: b"%PDF-")
    monkeypatch.setattr(class_folder, "TURN_WAIT_SECONDS", 0.01)
    async with class_folder._one_at_a_time:
        for _ in range(11):
            _assert_busy(await _folder(client, w["a1"], card["id"]))
    # nothing was counted, and both the turn and the person are free again
    for _ in range(10):
        assert (await _folder(client, w["a1"], card["id"])).status_code == 200
    assert (await _folder(client, w["a1"], card["id"])).status_code == 429


@requires_db
async def test_one_folder_under_way_per_person(client, factory, folder_r2, monkeypatch, limits_on):  # noqa: F811
    w = await class_world(factory, "person")
    card = await enroll_class(client, w["a1"], w["program"])
    drawing, finish = threading.Event(), threading.Event()

    def draw(data, photos):
        drawing.set()
        finish.wait(timeout=10)
        return b"%PDF-"

    monkeypatch.setattr(class_folder_pdf, "render_folder_pdf", draw)
    first = asyncio.create_task(_folder(client, w["a1"], card["id"]))
    try:
        assert await asyncio.to_thread(drawing.wait, 10)
        for _ in range(11):
            _assert_busy(await _folder(client, w["a1"], card["id"]))
    finally:
        finish.set()
    assert (await first).status_code == 200
    for _ in range(9):                                   # the first one counted, the refusals did not
        assert (await _folder(client, w["a1"], card["id"])).status_code == 200
    assert (await _folder(client, w["a1"], card["id"])).status_code == 429


@requires_db
async def test_a_failed_drawing_frees_the_turn(client, factory, folder_r2, monkeypatch):  # noqa: F811
    w = await class_world(factory, "crash")
    card = await enroll_class(client, w["a1"], w["program"])

    def draw(data, photos):
        raise RuntimeError("boom")

    with monkeypatch.context() as broken:
        broken.setattr(class_folder_pdf, "render_folder_pdf", draw)
        with pytest.raises(RuntimeError):
            await _folder(client, w["a1"], card["id"])
    assert (await _folder(client, w["a1"], card["id"])).status_code == 200


@requires_db
async def test_ten_downloads_an_hour_per_person(client, factory, monkeypatch, limits_on):  # noqa: F811
    w = await class_world(factory, "ten")
    card = await enroll_class(client, w["a1"], w["program"])
    honor = await _enroll(client, w["a1"], await _honor(factory, "diez"))

    monkeypatch.setattr(class_folder_pdf, "render_folder_pdf", lambda data, photos: b"%PDF-")
    assert (await _folder(client, w["a1"], honor["id"])).status_code == 404
    assert (await _folder(client, w["a2"], card["id"])).status_code == 403
    for _ in range(10):
        assert (await _folder(client, w["a1"], card["id"])).status_code == 200
    limited = await _folder(client, w["a1"], card["id"])
    assert limited.status_code == 429 and int(limited.headers["Retry-After"]) > 0
    assert (await _folder(client, w["guardian"], card["id"])).status_code == 200
    # a refusal is still a refusal, and it never counted
    assert (await _folder(client, w["a1"], honor["id"])).status_code == 404
    for _ in range(10):
        assert (await _folder(client, w["a2"], card["id"])).status_code == 403
