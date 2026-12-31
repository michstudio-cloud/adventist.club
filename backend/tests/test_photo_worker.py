"""The photos of a class folder are opened in a process of their own (app/services/photo_worker.py):
what a crafted file can do there, and that no process outlives its folder."""
import asyncio
import errno
import json
import os
import signal
import subprocess
import sys
import threading
import uuid
from io import BytesIO

import pytest
from PIL import Image

from app.config import settings
from app.services import class_folder, photo_worker
from app.services.class_folder import PhotoReader, PhotoWorker
from app.services.class_folder_pdf import render_folder_pdf
from app.services.photo_worker import shrink_photo
from tests.crafted_photos import crafted
from tests.folder_helpers import jpeg
from tests.test_class_folder_pdf import _data, _photos, _read, _requirement

FAILED = "No se pudo cargar la foto"
# Long enough for a busy machine: no test waits for it.
PLENTY = 60.0
only_linux = pytest.mark.skipif(
    sys.platform != "linux", reason="only Linux applies the memory limit of the process (RLIMIT_DATA)")


@pytest.fixture
def started(monkeypatch) -> list[subprocess.Popen]:
    """The processes that were started, with what each one was given as `options`."""
    processes = []

    class Recorded(subprocess.Popen):
        def __init__(self, *args, **options):
            super().__init__(*args, **options)
            self.options = options
            processes.append(self)

    monkeypatch.setattr(class_folder.subprocess, "Popen", Recorded)
    monkeypatch.setattr(class_folder, "PHOTO_SECONDS", PLENTY)
    monkeypatch.setattr(class_folder, "PHOTO_LAST_SECONDS", PLENTY)
    return processes


def _gone(process: subprocess.Popen) -> bool:
    """Ended and collected: a zombie still has its number."""
    try:
        os.kill(process.pid, 0)
    except ProcessLookupError:
        return True
    return False


def _fake(*args: str) -> PhotoWorker:
    # As a module: from the folder of the application, like the real one.
    return PhotoWorker((sys.executable, "-m", "tests.fake_photo_worker", *args))


def _saved(image: Image.Image, kind: str, **options) -> bytes:
    out = BytesIO()
    image.save(out, kind, **options)
    return out.getvalue()


def _turned() -> bytes:
    exif = Image.Exif()
    exif[0x0112] = 6
    return _saved(Image.new("RGB", (400, 200)), "JPEG", exif=exif, comment=b"private")


# ----------------------------------------------------------------------------
# A photo
# ----------------------------------------------------------------------------
@pytest.mark.parametrize("raw", [
    pytest.param(jpeg(2000, 1500), id="jpeg"),
    pytest.param(_turned(), id="turned"),
    pytest.param(_saved(Image.new("CMYK", (300, 200)), "JPEG"), id="cmyk"),
    pytest.param(_saved(Image.new("RGB", (300, 200)), "MPO", save_all=True,
                        append_images=[Image.new("RGB", (30, 20))]), id="mpo"),
    pytest.param(_saved(Image.new("P", (300, 200)), "PNG", transparency=0), id="png-palette"),
    pytest.param(_saved(Image.new("I;16", (300, 200)), "PNG"), id="png-16-bits"),
    pytest.param(_saved(Image.new("RGBA", (300, 200)), "WEBP"), id="webp"),
])
def test_every_format_comes_out_as_it_does_here(started, raw):
    """The process can open no file once it is limited: nothing of Pillow may be left to import."""
    worker = PhotoWorker()
    assert worker.shrink(raw, PLENTY) == shrink_photo(raw)
    worker.close()
    assert len(started) == 1 and _gone(started[0])


def test_the_photos_of_a_folder_share_a_process(started):
    reader = PhotoReader(read=lambda key, limit, seconds: jpeg(40 + int(key), 30))
    assert started == []                                   # none before the first photo
    assert all(reader(str(n)) for n in range(5)) and len(started) == 1
    reader.close()
    reader.close()
    assert _gone(started[0])


def test_a_photo_that_cannot_be_read_gets_another_process(started):
    bodies = {"0": b"not an image", "1": jpeg(40, 30)}
    reader = PhotoReader(read=lambda key, limit, seconds: bodies[key])
    assert reader("0") is None and _gone(started[0])
    assert reader("1") and len(started) == 2
    reader.close()


# ----------------------------------------------------------------------------
# A process that fails
# ----------------------------------------------------------------------------
def test_a_crash_costs_one_photo(started):
    bodies = [jpeg(40, 30), b"crash", jpeg(50, 30)]
    reader = PhotoReader(read=lambda key, limit, seconds: bodies[int(key)], worker=_fake())
    text, images = _read(render_folder_pdf(_data(_requirement(photos=_photos(3))), reader))
    assert len(images) == 2 and text.count(FAILED) == 1
    assert started[0].returncode == -signal.SIGABRT
    assert len(started) == 2 and all(map(_gone, started))


def test_a_process_that_hangs_costs_one_photo(started, monkeypatch):
    bodies = [jpeg(40, 30), b"hang", jpeg(50, 30)]

    def read(key, limit, seconds):
        monkeypatch.setattr(class_folder, "PHOTO_SECONDS", 0.1 if key == "1" else PLENTY)
        return bodies[int(key)]

    reader = PhotoReader(read=read, worker=_fake())
    text, images = _read(render_folder_pdf(_data(_requirement(photos=_photos(3))), reader))
    assert len(images) == 2 and text.count(FAILED) == 1
    assert started[0].returncode == -signal.SIGKILL
    assert len(started) == 2 and all(map(_gone, started))


def test_a_process_that_does_not_read_is_ended_too(started):
    """The photo is larger than the pipe: writing it is a wait as well."""
    worker = _fake("deaf")
    with pytest.raises(ValueError, match="took too long"):
        worker.shrink(bytes(5_000_000), 0.1)
    assert _gone(started[0])


def test_the_seconds_of_a_photo(monkeypatch):
    """What is left for the folder, up to a limit, and a little for one that has just arrived."""
    now, given = [0.0], []

    class Worker(PhotoWorker):
        def shrink(self, raw, seconds):
            given.append(seconds)
            return b"photo"

    reader = PhotoReader(read=lambda key, limit, seconds: b"", clock=lambda: now[0], worker=Worker())
    for now[0] in (0.0, 35.0, 44.5):
        assert reader("a")
    assert given == [class_folder.PHOTO_SECONDS, 10.0, class_folder.PHOTO_LAST_SECONDS]


def test_an_answer_too_long_is_not_read(started, monkeypatch):
    monkeypatch.setattr(class_folder, "PHOTO_MAX_BYTES", 100)
    with pytest.raises(ValueError, match="wrong answer"):
        _fake().shrink(bytes(101), PLENTY)
    assert _gone(started[0])


@pytest.mark.parametrize("reply", [
    pytest.param(b"not a photo", id="nothing"),
    pytest.param(b"", id="empty"),
    pytest.param(_saved(Image.new("RGB", (30, 20)), "PNG"), id="png"),
    pytest.param(jpeg(40, 30)[:100], id="cut"),
])
def test_an_answer_that_is_not_a_jpeg_costs_one_photo(started, reply):
    bodies = [reply, jpeg(40, 30)]
    reader = PhotoReader(read=lambda key, limit, seconds: bodies[int(key)], worker=_fake())
    text, images = _read(render_folder_pdf(_data(_requirement(photos=_photos(2))), reader))
    assert len(images) == 1 and text.count(FAILED) == 1
    assert all(map(_gone, started))


def test_a_process_that_cannot_start_costs_the_photo():
    reader = PhotoReader(read=lambda key, limit, seconds: b"", worker=PhotoWorker(("/nonexistent/python",)))
    assert reader("a") is None


# ----------------------------------------------------------------------------
# No process outlives its folder
# ----------------------------------------------------------------------------
def test_the_process_is_gone_before_the_pdf_is_saved(started, monkeypatch):
    from app.services import class_folder_pdf

    gone, save = [], class_folder_pdf._NumberedCanvas.save
    monkeypatch.setattr(class_folder_pdf._NumberedCanvas, "save",
                        lambda self: gone.append(_gone(started[0])) or save(self))
    reader = PhotoReader(read=lambda key, limit, seconds: jpeg(40, 30))
    render_folder_pdf(_data(_requirement(photos=_photos(1))), reader)
    assert gone == [True]


def test_a_drawing_that_fails_leaves_no_process(started):
    def read(key, limit, seconds):
        if key == "1":
            raise RuntimeError("boom")
        return jpeg(40, 30)

    with pytest.raises(RuntimeError):
        render_folder_pdf(_data(_requirement(photos=_photos(2))), PhotoReader(read=read))
    assert len(started) == 1 and _gone(started[0])


async def test_a_cancelled_folder_leaves_no_process(started, monkeypatch):
    """The turn stays taken until the thread has ended: two folders are never drawn at once."""
    class Session:
        async def rollback(self):
            pass

    asked, bodies = threading.Event(), {"0": jpeg(40, 30), "1": b"hang", "2": jpeg(50, 30)}

    def read(key, limit, seconds):
        if key == "1":
            asked.set()
        return bodies[key]

    monkeypatch.setattr(class_folder, "PhotoReader", lambda: PhotoReader(read=read, worker=_fake()))
    data, person = _data(_requirement(photos=_photos(3))), uuid.uuid4()
    drawing = asyncio.create_task(class_folder.build_folder(Session(), person, data))
    assert await asyncio.to_thread(asked.wait, PLENTY)
    drawing.cancel()
    with pytest.raises(asyncio.CancelledError):
        await drawing
    assert class_folder._one_at_a_time.locked() and person in class_folder._under_way
    async with asyncio.timeout(PLENTY / 2):                # what is left of the hung photo is more
        async with class_folder._one_at_a_time:
            assert len(started) == 1 and _gone(started[0]) and class_folder._under_way == set()
    bodies["1"] = jpeg(60, 30)
    assert (await class_folder.build_folder(Session(), person, data)).startswith(b"%PDF-")
    assert len(started) == 2 and _gone(started[1])


def test_a_cancelled_reader_gives_nothing(started):
    reader = PhotoReader(read=lambda key, limit, seconds: jpeg(40, 30))
    reader.cancel()
    assert reader.exhausted and reader("a") is None and all(map(_gone, started))


# ----------------------------------------------------------------------------
# What the process may do
# ----------------------------------------------------------------------------
def test_the_process_is_given_no_secrets(started, monkeypatch):
    monkeypatch.setenv("R2_SECRET_ACCESS_KEY", "secret")
    worker = PhotoWorker()
    worker.shrink(jpeg(40, 30), PLENTY)
    worker.close()
    [options] = [process.options for process in started]
    assert options["env"] == {"LC_ALL": "C.UTF-8"}
    assert not set(options["env"]) & set(type(settings).model_fields)
    assert options["cwd"] == class_folder.WORKER_FOLDER and options["stderr"] == subprocess.DEVNULL


def _python(code: str, *args: str) -> subprocess.CompletedProcess:
    """`code` in a process of its own, with the variables of this one: it may import the app."""
    return subprocess.run([sys.executable, "-c", code, *args], cwd=class_folder.WORKER_FOLDER,
                          capture_output=True, text=True, timeout=300)


def test_the_process_imports_nothing_of_the_application():
    done = _python("import sys, app.services.photo_worker\n"
                   "print(sorted(m for m in sys.modules if m.split('.')[0] in"
                   " ('app', 'fastapi', 'sqlalchemy', 'pydantic', 'boto3')))")
    assert done.stdout.strip() == "['app', 'app.services', 'app.services.photo_worker']", done.stderr


def test_the_process_opens_no_file_and_no_connection():
    done = _python(
        "import os, socket\n"
        "from app.services import photo_worker\n"
        "photo_worker._limit_the_process()\n"
        "for attempt in (lambda: os.open('/dev/null', os.O_RDONLY), socket.socket):\n"
        "    try: attempt()\n"
        "    except OSError as exc: print(exc.errno)\n")
    assert done.stdout.split() == [str(errno.EMFILE)] * 2, done.stderr


def test_a_photo_has_its_seconds_of_processor():
    done = _python(
        "from app.services import photo_worker\n"
        "photo_worker.CPU_SECONDS = 0\n"
        "photo_worker._limit_the_photo()\n"
        "while True: pass\n")
    assert done.returncode == -signal.SIGXCPU


def test_a_system_that_does_not_apply_the_limit_opens_no_photo():
    done = _python(
        "import sys\n"
        "from app.services import photo_worker\n"
        "sys.platform = 'linux'\n"
        "photo_worker.resource.setrlimit = lambda *args: None\n"
        "photo_worker.main()\n")
    assert done.returncode == photo_worker.NOT_LIMITED


# ----------------------------------------------------------------------------
# Crafted files
# ----------------------------------------------------------------------------
MEASURE = """
import json, resource, sys
from pathlib import Path
from app.services.class_folder import PhotoReader

def peak():
    used = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return used / 1e6 if sys.platform == "darwin" else used / 1e3

files = [(path.name, path.read_bytes()) for path in sorted(Path(sys.argv[1]).iterdir())]
reader = PhotoReader(read=lambda key, limit, seconds: dict(files)[key])
before, given = peak(), {}
for name, _ in files:
    given[name] = reader(name) is not None
reader.close()
print(json.dumps({"grown": peak() - before, "given": given}))
"""


@pytest.fixture(scope="module")
def crafted_files() -> dict[str, bytes]:
    files = crafted()
    # Within reach of a member, or they would prove nothing.
    assert all(len(raw) <= class_folder.private_storage.MAX_IMAGE_SIZE_BYTES for raw in files.values())
    # Without a memory limit this one asks for tens of gigabytes: not on a developer's machine.
    if sys.platform != "linux":
        del files["exif-jpeg-gigabytes"]
    return files


def test_a_crafted_file_takes_no_memory_from_the_server(crafted_files, tmp_path):
    for name, raw in crafted_files.items():
        (tmp_path / name).write_bytes(raw)
    done = _python(MEASURE, str(tmp_path))
    assert done.returncode == 0, done.stderr
    result = json.loads(done.stdout)
    assert result["given"].keys() == crafted_files.keys()
    assert result["grown"] < 8, result                     # megabytes; in one process, up to 400


@only_linux
def test_a_crafted_file_is_a_placeholder(crafted_files, started):
    for name in ("exif-jpeg", "exif-png", "exif-webp", "exif-jpeg-gigabytes", "sof"):
        started.clear()
        bodies = [crafted_files[name], jpeg(40, 30)]
        reader = PhotoReader(read=lambda key, limit, seconds: bodies[int(key)])
        text, images = _read(render_folder_pdf(_data(_requirement(photos=_photos(2))), reader))
        assert (len(images), text.count(FAILED)) == (1, 1), name
        assert len(started) == 2 and all(map(_gone, started)), name


@only_linux
def test_the_process_applies_its_memory_limit():
    done = _python(
        "from app.services import photo_worker\n"
        "photo_worker._limit_the_process()\n"
        "bytearray(photo_worker.MEMORY_BYTES // 2)\n"
        "try: bytearray(photo_worker.MEMORY_BYTES)\n"
        "except MemoryError: print('refused')\n")
    assert done.stdout.strip() == "refused", done.stderr
