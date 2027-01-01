"""Shared helpers of the club agenda tests."""

import itertools
import uuid
from datetime import datetime, timezone

from fastapi.encoders import jsonable_encoder

from tests.conftest import fetch_one
from tests.folder_helpers import class_world
from tests.join_helpers import execute
from tests.test_portfolio import _honor

# Today, as the API counts it for the list of a meeting: the UTC date.
DAY = datetime.now(timezone.utc).date()

_titles = itertools.count(1)


async def _published_honor(factory, label: str, *, ministry: bool) -> dict:
    """A published honor of pathfinders, or of no ministry: `{id, slug, name}`."""
    honor = await _honor(factory, label)
    if not ministry:
        await execute(
            "UPDATE honors SET ministry_id = NULL WHERE id = :id", id=uuid.UUID(honor["id"])
        )
    return {"id": honor["id"], "slug": f"{factory.prefix}-{label}", "name": honor["name"]}


async def agenda_world(factory, label: str, *, zone: str | None = "America/Matamoros") -> dict:
    """`folder_helpers.class_world` in a club whose time zone is `zone` (none when `None`).

    `club_name`; `other_club_id`: the club of `x1`; `honor` (of no ministry) and `honor_p` (of
    pathfinders): published honors, `{id, slug, name}`.
    """
    w = await class_world(factory, label)
    club_id = uuid.UUID(w["club"]["id"])
    await execute("UPDATE organizations SET time_zone = :z WHERE id = :id", z=zone, id=club_id)
    club = await fetch_one("SELECT name FROM organizations WHERE id = :id", id=club_id)
    other = await fetch_one(
        "SELECT club_id FROM club_memberships WHERE id = :id",
        id=uuid.UUID(w["x1"]["membership_id"]),
    )
    return {
        **w,
        "club_name": club["name"],
        "other_club_id": str(other["club_id"]),
        "honor": await _published_honor(factory, f"{label}-honor", ministry=False),
        "honor_p": await _published_honor(factory, f"{label}-honor-p", ministry=True),
    }


def url(w: dict, path: str = "") -> str:
    return f"/api/v1/clubs/{w['club']['id']}{path}"


async def call(client, w: dict, actor: str, method: str, path: str, body=None, **params):
    """The response to `actor` at `path` of the club. Dates and hours may come as such."""
    return await client.request(
        method, url(w, path), json=jsonable_encoder(body), params=params,
        headers=w[actor]["headers"],
    )


async def new_meeting(client, w: dict, actor: str = "director", **body) -> dict:
    """A meeting of today with a title of its own, unless `body` says otherwise."""
    body = {"held_on": DAY, "title": f"Reunión {next(_titles)}", **body}
    response = await call(client, w, actor, "POST", "/meetings", body)
    assert response.status_code == 201, response.text
    return response.json()


async def add_item(client, w: dict, meeting_id: str, actor: str = "director", **body):
    return await call(client, w, actor, "POST", f"/meetings/{meeting_id}/plan", body)


async def take_list(
    client, w: dict, meeting_id: str, statuses: dict[str, str], actor: str = "director"
):
    """Takes the list: `statuses` goes by the key of each person in `w`."""
    entries = [
        {"membership_id": w[key]["membership_id"], "status": status}
        for key, status in statuses.items()
    ]
    return await call(
        client, w, actor, "PUT", f"/meetings/{meeting_id}/attendance", {"entries": entries}
    )


async def agenda_of(client, viewer: dict | None, person: dict, club_id: str, **params):
    """The agenda of `person` in that club, asked by `viewer` (nobody signed in when `None`)."""
    return await client.get(
        f"/api/v1/users/{person['id']}/agenda",
        params={"club_id": club_id, **params},
        headers=viewer["headers"] if viewer else None,
    )
