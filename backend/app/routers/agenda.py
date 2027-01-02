"""The public address of a person's calendar (app/services/agenda_feed.py). A calendar app reads it
straight against this API, with no session: the secret of the address is all it brings."""
from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db
from app.rate_limit import AGENDA_FEED_LIMIT
from app.services import agenda_feed

router = APIRouter(prefix="/api/v1/agenda", tags=["agenda"])


@router.get("/feed/{secret}.ics", response_class=Response)
async def read_feed(secret: str, db: AsyncSession = Depends(get_db)):
    owner = await agenda_feed.owner_of(db, secret)
    if owner is None:
        # Word for word what a route that does not exist answers.
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
    AGENDA_FEED_LIMIT.hit(owner.id)
    return Response(
        await agenda_feed.calendar_of(db, owner),
        media_type="text/calendar; charset=utf-8",
        headers={"Cache-Control": "private, max-age=900"},
    )
