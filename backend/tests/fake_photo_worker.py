"""A stand-in for `python -m app.services.photo_worker` that obeys the photo it is given: b"crash"
ends it, b"hang" stops it, and anything else comes back as it is. With the argument `deaf` it
never reads. Stopped is a minute at most: nothing is left behind if the tests are killed."""
import os
import sys
import threading

from app.services.photo_worker import LENGTH, OK, REPLY

STOPPED_SECONDS = 60


def stop() -> None:
    threading.Event().wait(STOPPED_SECONDS)
    sys.exit(1)


if sys.argv[1:] == ["deaf"]:
    stop()
while head := sys.stdin.buffer.read(LENGTH.size):
    raw = sys.stdin.buffer.read(*LENGTH.unpack(head))
    if raw == b"crash":
        os.abort()
    if raw == b"hang":
        stop()
    sys.stdout.buffer.write(REPLY.pack(OK, len(raw)) + raw)
    sys.stdout.buffer.flush()
