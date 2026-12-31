"""The live channel (app/services/live.py): the pass and the stream.

The web asks for a pass through its proxy, with the session, and opens the stream straight against
this API with it: that connection carries neither cookies nor a session header.
"""
from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.config import settings
from app.db import SessionLocal
from app.deps import get_current_user, load_user_by_subject
from app.models import User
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
    async with SessionLocal() as db:
        user = await load_user_by_subject(db, claims["sub"]) if claims else None
        if user is None or user.status != "ACTIVE":
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, INVALID_TICKET, headers=ANY_ORIGIN)
        topics = await live.topics_for(db, user)
    try:
        sub = live.broker.subscribe(user.id, topics)
    except live.TooManyConnections:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS, TOO_MANY_CONNECTIONS, headers=ANY_ORIGIN
        ) from None
    return LiveStream(sub)
