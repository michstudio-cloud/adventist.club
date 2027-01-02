"""The live channel (app/services/live.py): the pass and the stream.

The web asks for a pass through its proxy, with the session, and opens the stream straight against
this API with it: that connection carries neither cookies nor a session header.
"""
import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.config import settings
from app.db import SessionLocal
from app.deps import get_current_user
from app.models import User
from app.monitoring import hide_feed_secret
from app.security import LIVE_TICKET_SECONDS, TOKEN_LIVE, create_live_ticket, decode_claims
from app.services import live

router = APIRouter(prefix="/api/v1/live", tags=["live"])

STREAM_PATH = "/api/v1/live/stream"
ANY_ORIGIN = {"Access-Control-Allow-Origin": "*"}

INVALID_TICKET = "invalid_ticket"
TOO_MANY_CONNECTIONS = "too_many_connections"


class LiveTicket(BaseModel):
    ticket: str
    expires_in: int
    stream_url: str


class LiveStream(StreamingResponse):
    """The stream of a subscription, which it always gives back. Not in the generator: the
    `finally` of one that never started does not run."""

    media_type = "text/event-stream"

    def __init__(self, sub: live.Subscription):
        super().__init__(
            live.events(sub),
            headers={
                "Cache-Control": "no-store, no-transform",
                "X-Accel-Buffering": "no",
                **ANY_ORIGIN,
            },
        )
        self._sub = sub

    async def __call__(self, scope, receive, send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            live.broker.unsubscribe(self._sub)


class AppCORS(CORSMiddleware):
    """The CORS of the app, except for the stream, which answers `*` by itself: this middleware
    would replace it with the caller's origin and allow credentials."""

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "http" and scope["path"] == STREAM_PATH:
            await self.app(scope, receive, send)
        else:
            await super().__call__(scope, receive, send)


class NoTicketInAccessLog(logging.Filter):
    """uvicorn writes each address to its access log with the query, and the stream's query is the
    pass: that line goes out without it, and that of a calendar without the secret of its path.
    Its arguments are (client, method, address, version, status)."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str):
            address = hide_feed_secret(args[2])
            path, mark, _ = address.partition("?")
            if mark and path.endswith(STREAM_PATH):
                address = path
            record.args = (*args[:2], address, *args[3:])
        return True


def hide_ticket_from_access_log() -> None:
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(known, NoTicketInAccessLog) for known in access.filters):
        access.addFilter(NoTicketInAccessLog())


def _invalid_ticket() -> HTTPException:
    return HTTPException(status.HTTP_401_UNAUTHORIZED, INVALID_TICKET, headers=ANY_ORIGIN)


def _too_many() -> HTTPException:
    return HTTPException(
        status.HTTP_429_TOO_MANY_REQUESTS, TOO_MANY_CONNECTIONS, headers=ANY_ORIGIN
    )


@router.post("/ticket", response_model=LiveTicket)
async def live_ticket(response: Response, current_user: User = Depends(get_current_user)):
    response.headers["Cache-Control"] = "no-store"
    return LiveTicket(
        ticket=create_live_ticket(current_user.id),
        expires_in=LIVE_TICKET_SECONDS,
        stream_url=settings.PUBLIC_BASE_URL.rstrip("/") + STREAM_PATH,
    )


@router.get("/stream", response_class=StreamingResponse)
async def live_stream(ticket: str = ""):
    # No `Depends(get_db)`: it would keep a database connection until the stream ends.
    claims = decode_claims(ticket, TOKEN_LIVE)
    # Spent before anything else, also when the answer is going to be 429: a pass opens once.
    if claims is None or not live.tickets.spend(claims.get("jti"), expires=float(claims["exp"])):
        raise _invalid_ticket()
    user_id = uuid.UUID(claims["sub"])
    if live.broker.is_full(user_id):  # a client that keeps retrying costs no query
        raise _too_many()
    async with SessionLocal() as db:
        user = await db.get(User, user_id)
        if user is None or user.status != "ACTIVE":
            raise _invalid_ticket()
        topics = await live.topics_for(db, user)
    try:
        sub = live.broker.subscribe(user_id, topics)
    except live.TooManyConnections:
        raise _too_many() from None
    return LiveStream(sub)
