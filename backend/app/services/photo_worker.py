"""The shrinking of ONE uploaded photo at a time, in a process of its own.

    python -m app.services.photo_worker

What a member uploads is only bytes, and a small file can make Pillow ask for hundreds of
megabytes. Here the worst it can do is end this process: `class_folder.PhotoWorker` starts it,
talks to it and replaces it. It imports Pillow and the standard library, nothing of the
application: no settings, no database, no secrets.

stdin: the length of a photo (`LENGTH`) and its bytes, over and over until the end of the file.
stdout: for each one, `OK` or `FAILED` and a length (`REPLY`), then the JPEG or a short reason.
"""
import resource
import struct
import sys
from io import BytesIO

from PIL import Image, ImageOps

LENGTH = struct.Struct(">I")
REPLY = struct.Struct(">BI")
OK, FAILED = 0, 1

# Of private writable memory (RLIMIT_DATA), the interpreter included.
MEMORY_BYTES = 160_000_000
# Per photo, and for the whole life of the process, which serves one folder.
CPU_SECONDS = 15
CPU_SECONDS_ALTOGETHER = 60
# The exit code when the system accepts the memory limit and does not apply it.
NOT_LIMITED = 3

PHOTO_MAX_PX = 1000
PHOTO_JPEG_QUALITY = 72
# By the size in the header, before decoding: what fits in MEMORY_BYTES.
# A JPEG counts whole, although most are decoded at a fraction: the decoder of a progressive one,
# or of one with a scan per colour, holds every coefficient. The web sends 2000 px at most.
JPEG_MAX_PIXELS = 12_200_000
CMYK_MAX_PIXELS = 9_000_000
PNG_MAX_PIXELS = 6_000_000
WEBP_MAX_PIXELS = 4_200_000
# This and the next one are a quick refusal, not the protection: such a file would use up the
# seconds of the folder's other photos before the limits of the process stopped it.
# The decoder goes over the whole photo once per scan, however small the file. A progressive JPEG
# has 10, or 18 in CMYK; the rest is room for what the count takes for a scan (`shrink_photo`),
# such as those of the thumbnail a camera leaves inside.
JPEG_MAX_SCANS = 40
# Pillow keeps an object per metadata segment (APP0 to APP15, and comments) while it opens the
# file. A camera writes a few dozen at most, but the count is blind (`shrink_photo`), and the
# bytes of a profile, a thumbnail or a clip hold one of these 17 pairs by chance every 4 KB:
# 2 000 leaves room for some 7 MB of them.
JPEG_SEGMENTS = tuple(bytes((0xFF, marker)) for marker in (*range(0xE0, 0xF0), 0xFE))
JPEG_MAX_SEGMENTS = 2000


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


def _limit_the_process() -> None:
    """Before the first photo. Whatever the system refuses ends the process: no photo is opened
    without its limits."""
    # What Pillow leaves for later: from here on nothing can be imported.
    from PIL import ImagePalette, MpoImagePlugin, TiffImagePlugin, WebPImagePlugin  # noqa: F401

    Image.preinit()
    if sys.platform == "linux":  # macOS, where it is developed, does not apply it
        resource.setrlimit(resource.RLIMIT_DATA, (MEMORY_BYTES, MEMORY_BYTES))
        try:
            bytearray(MEMORY_BYTES)
        except MemoryError:
            pass
        else:
            sys.exit(NOT_LIMITED)
        try:  # if the whole machine runs out of memory, this process goes first, not the server
            with open("/proc/self/oom_score_adj", "w") as score:
                score.write("1000")
        except OSError:
            pass
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    # Not one file or connection more than the pipes it already has.
    resource.setrlimit(resource.RLIMIT_NOFILE, (0, 0))


def _limit_the_photo() -> None:
    """CPU_SECONDS more from here. Past them the system ends the process."""
    usage = resource.getrusage(resource.RUSAGE_SELF)
    seconds = int(usage.ru_utime + usage.ru_stime) + 1 + CPU_SECONDS
    resource.setrlimit(
        resource.RLIMIT_CPU, (min(seconds, CPU_SECONDS_ALTOGETHER), CPU_SECONDS_ALTOGETHER)
    )


def main() -> None:
    _limit_the_process()
    source, sink = sys.stdin.buffer, sys.stdout.buffer
    while len(head := source.read(LENGTH.size)) == LENGTH.size:
        raw = source.read(*LENGTH.unpack(head))
        _limit_the_photo()
        try:
            status, body = OK, shrink_photo(raw)
        except ValueError as exc:
            status, body = FAILED, b"memory" if isinstance(exc.__cause__, MemoryError) else b"unreadable"
        sink.write(REPLY.pack(status, len(body)))
        sink.write(body)
        sink.flush()


if __name__ == "__main__":
    main()
