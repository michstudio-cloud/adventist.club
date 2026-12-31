"""A stand-in for `python -m app.services.photo_worker` that obeys the photo it is given: b"crash"
ends it, b"hang" stops it for good, and anything else comes back as it is. With the argument
`deaf` it never reads."""
import os
import sys
import threading

from app.services.photo_worker import LENGTH, OK, REPLY

if sys.argv[1:] == ["deaf"]:
    threading.Event().wait()
while head := sys.stdin.buffer.read(LENGTH.size):
    raw = sys.stdin.buffer.read(*LENGTH.unpack(head))
    if raw == b"crash":
        os.abort()
    if raw == b"hang":
        threading.Event().wait()
    sys.stdout.buffer.write(REPLY.pack(OK, len(raw)) + raw)
    sys.stdout.buffer.flush()
