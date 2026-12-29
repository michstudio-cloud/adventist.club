"""What belongs to the whole club (D4) is closed to a ministry reach; cargos follow the reach;
a ministry direction enters only the events of its ministry."""
import uuid
from datetime import date

from app.db import SessionLocal
from app.models import Event, EventRegistration, User
from app.services import attendance, club_logo
from app.services.event_access import event_roles
from tests.conftest import fetch_all, fetch_one, module_factory, requires_db
from tests.join_helpers import club_with, execute
from tests.reach_helpers import TWO, staff, world

factory = module_factory("clubwide")

pytestmark = requires_db

CLUB_WIDE_ONLY = "club_wide_only"
TITLE_FIXED = "direction_title_fixed"
OFFICER_NOT_FOUND = "Cargo no encontrado en este club"
DIRECTION_ONLY = "La secretaría no nombra los cargos de dirección ni subdirección"
NOT_MANAGER = "No tienes permiso para gestionar los miembros de este club"
LOCATION_OF_OWN = "You can only set the location of your own club"
PLACEMENT_OF_OWN = "Sólo la dirección de ese club declara su iglesia"
PROFILE = {"meeting_day": "Domingo", "accepts_requests": False}
SHEET = {
    "points_enabled": False,
    "punctuality_points": 1,
    "marks": [
        {"key": "uniforme", "label": "Uniforme", "points": 2, "enabled": True},
        {"key": "biblia", "label": "Biblia", "points": 2, "enabled": True},
        {"key": "cuota", "label": "Cuota", "points": 0, "enabled": True},
    ],
}


def _club(w: dict, tail: str = "") -> str:
    return f"/api/v1/clubs/{w['club']['id']}{tail}"


async def _call(client, w: dict, actor: str, method: str, tail: str, body: dict | None = None):
    return await client.request(method, _club(w, tail), json=body, headers=w[actor]["headers"])


def _refused(response, status: int, detail: str) -> None:
    assert response.status_code == status, response.text
    assert response.json()["detail"] == detail


def _ok(response):
    assert response.status_code == 200, response.text
    return response.json()


def _logo_gated(w: dict) -> list[tuple[str, str, dict]]:
    """Every route behind `club_logo.require_logo_rights`."""
    media = f"/api/v1/media/clubs/{w['club']['id']}"
    image = {"files": {"file": ("image.png", b"not an image", "image/png")}}
    return [
        ("PATCH", _club(w, "/brand"), {"json": {"tagline": "Otro lema"}}),
        ("GET", _club(w, "/sites"), {}),
        ("POST", f"{media}/logo", image),
        ("DELETE", f"{media}/logo", {}),
        ("POST", f"{media}/brand/icon", image),
        ("DELETE", f"{media}/brand/icon", {}),
    ]


def _place_routes(w: dict) -> list[tuple[str, str, dict]]:
    org = f"/api/v1/org-nodes/clubs/{w['club']['id']}"
    return [
        ("PUT", f"{org}/location", {"json": {"latitude": 19.4, "longitude": -99.1}}),
        ("PUT", f"{org}/placement-proposal", {"json": {"church_name": "Otra iglesia"}}),
    ]


async def _state(w: dict) -> list:
    club_id = uuid.UUID(w["club"]["id"])
    return [
        await fetch_all(sql, id=club_id)
        for sql in (
            "SELECT * FROM organizations WHERE id = :id",
            "SELECT * FROM club_brands WHERE club_id = :id",
            "SELECT * FROM club_sheet_settings WHERE club_id = :id",
        )
    ]


async def _officer(person: dict, club: dict, title: str, *, closed: bool = False) -> str:
    officer_id = uuid.uuid4()
    await execute(
        "INSERT INTO club_officers (id, club_id, membership_id, title, since, until)"
        " VALUES (:id, :club, :membership, :title, :since, :until)",
        id=officer_id,
        club=uuid.UUID(club["id"]),
        membership=uuid.UUID(person["membership_id"]),
        title=title,
        since=date(2026, 1, 1),
        until=date(2026, 2, 1) if closed else None,
    )
    return str(officer_id)


async def _ja(factory, label: str, w: dict) -> str:
    """Adds `ja`, a director without ministry with the open JA cargo: the cargo's id."""
    w["ja"] = await staff(factory, f"{label}-ja", w["club"], "CLUB_DIRECTOR")
    return await _officer(w["ja"], w["club"], "DIRECTOR_JA")


async def _open(officer_id: str) -> bool:
    row = await fetch_one(
        "SELECT until FROM club_officers WHERE id = :id", id=uuid.UUID(officer_id)
    )
    return row["until"] is None


async def test_club_wide_settings_are_closed_to_a_ministry(client, factory, r2):
    w = await world(factory, "closed")
    club_id = uuid.UUID(w["club"]["id"])
    # Something to lose: a logo, a brand with an image, saved sheet settings.
    await execute(
        "UPDATE organizations SET logo_url = 'https://media.test/logos/a.webp' WHERE id = :id",
        id=club_id,
    )
    await execute(
        "INSERT INTO club_brands (club_id, slug, tagline, icon_url)"
        " VALUES (:id, :slug, 'Un lema', 'https://media.test/clubs/icon.webp')",
        id=club_id,
        slug=f"cw-{uuid.uuid4().hex[:12]}",
    )
    _ok(await _call(client, w, "director", "PUT", "/sheet-settings",
                    {**SHEET, "points_enabled": True}))
    before = await _state(w)

    for actor in ("dir_a", "sec_a"):
        _refused(await _call(client, w, actor, "PATCH", "/profile", PROFILE), 403, CLUB_WIDE_ONLY)
        _refused(
            await _call(client, w, actor, "PUT", "/sheet-settings", SHEET), 403, CLUB_WIDE_ONLY
        )
    _refused(await _call(client, w, "dir_a", "PATCH", "/profile", {"logo_url": None}),
             403, CLUB_WIDE_ONLY)
    for method, url, sent in _logo_gated(w) + _place_routes(w):
        response = await client.request(method, url, headers=w["dir_a"]["headers"], **sent)
        _refused(response, 403, CLUB_WIDE_ONLY)

    assert await _state(w) == before


async def test_who_had_no_right_keeps_todays_answer(client, factory, r2):
    """The reach is asked after the permission of each route."""
    w = await world(factory, "order")
    for actor in ("ins_a", "cou_a", "a1"):
        _refused(await _call(client, w, actor, "PATCH", "/profile", PROFILE), 403, NOT_MANAGER)
        _refused(await _call(client, w, actor, "PUT", "/sheet-settings", SHEET),
                 403, attendance.FORBIDDEN)
    # The secretary edits the profile, never the logo.
    _refused(await _call(client, w, "sec_a", "PATCH", "/profile", {"logo_url": None}),
             403, club_logo.LOGO_FORBIDDEN)
    for actor in ("sec_a", "ins_a", "a1"):
        headers = w[actor]["headers"]
        for method, url, sent in _logo_gated(w):
            response = await client.request(method, url, headers=headers, **sent)
            _refused(response, 403, club_logo.LOGO_FORBIDDEN)
        details = (LOCATION_OF_OWN, PLACEMENT_OF_OWN)
        for (method, url, sent), detail in zip(_place_routes(w), details, strict=True):
            _refused(await client.request(method, url, headers=headers, **sent), 403, detail)


async def test_the_club_direction_and_the_ja_keep_them(client, factory):
    association = await factory.org("keep-assoc", "association")
    w = await world(factory, "keep", association)
    await _ja(factory, "keep", w)
    for actor in ("director", "ja"):
        profile = _ok(await _call(client, w, actor, "PATCH", "/profile", PROFILE))["profile"]
        assert (profile["meeting_day"], profile["accepts_requests"]) == ("Domingo", False)
        saved = _ok(await _call(client, w, actor, "PUT", "/sheet-settings", SHEET))
        assert saved["points_enabled"] is False
        _ok(await _call(client, w, actor, "PATCH", "/brand", {"tagline": f"Lema de {actor}"}))
        for method, url, sent in _place_routes(w):
            _ok(await client.request(method, url, headers=w[actor]["headers"], **sent))


async def test_a_ministry_direction_of_a_one_ministry_club_edits_the_club(client, factory):
    club = await club_with(factory, "single", ["adventurers"])
    w = {
        "club": club,
        "dir_a": await staff(factory, "single-dir", club, "CLUB_DIRECTOR", "adventurers"),
    }
    _ok(await _call(client, w, "dir_a", "PATCH", "/profile", PROFILE))
    _ok(await _call(client, w, "dir_a", "PUT", "/sheet-settings", SHEET))


async def test_reading_the_club_is_open(client, factory):
    w = await world(factory, "read")
    _ok(await _call(client, w, "director", "PATCH", "/brand", {"tagline": "Un lema"}))
    for tail in ("/profile", "/sheet-settings", "/brand"):
        read = _ok(await _call(client, w, "dir_a", "GET", tail))
        assert read == _ok(await _call(client, w, "director", "GET", tail))


async def test_cargos_follow_the_reach(client, factory):
    w = await world(factory, "cargos")
    mine = await _officer(w["a1"], w["club"], "TESORERO")
    mine_closed = await _officer(w["a1"], w["club"], "CAPELLAN", closed=True)
    theirs = await _officer(w["p1"], w["club"], "TESORERO")
    theirs_closed = await _officer(w["p1"], w["club"], "CAPELLAN", closed=True)
    of_nobody = await _officer(w["n1"], w["club"], "TESORERO")

    async def listed(actor: str, query: str = "") -> set[str]:
        rows = _ok(await _call(client, w, actor, "GET", f"/officers{query}"))
        return {row["id"] for row in rows}

    history = "?include_closed=true"
    for actor in ("dir_a", "sec_a"):
        assert await listed(actor) == {mine}
        assert await listed(actor, history) == {mine, mine_closed}
        for officer_id in (theirs, theirs_closed, of_nobody):
            tail = f"/officers/{officer_id}"
            _refused(await _call(client, w, actor, "PATCH", tail, {"until": "2026-03-01"}),
                     404, OFFICER_NOT_FOUND)
            _refused(await _call(client, w, actor, "DELETE", tail), 404, OFFICER_NOT_FOUND)
    assert await _open(theirs) and await _open(of_nobody)
    assert await listed("director") == {mine, theirs, of_nobody}
    assert await listed("director", history) == {
        mine, mine_closed, theirs, theirs_closed, of_nobody
    }

    # Their own, and everybody's for the club direction.
    _ok(await _call(client, w, "dir_a", "PATCH", f"/officers/{mine}", {"until": "2099-01-01"}))
    for actor, officer_id in (("dir_a", mine), ("director", theirs)):
        closed = await _call(client, w, actor, "DELETE", f"/officers/{officer_id}")
        assert closed.status_code == 204, closed.text
        assert not await _open(officer_id)


async def test_the_ja_title(client, factory):
    association = await factory.org("title-assoc", "association")
    w = await world(factory, "title", association)
    cargo = await _ja(factory, "title", w)
    w["secretary"] = await staff(factory, "title-sec", w["club"], "CLUB_SECRETARY")
    single = {"club": await club_with(factory, "title-single", ["adventurers"])}
    single["only"] = await staff(
        factory, "title-only", single["club"], "CLUB_DIRECTOR", "adventurers"
    )
    of_single = await _ja(factory, "title-single", single)
    w["master"] = await factory.user("title-master", "MASTER_GC")
    w["admin"] = await factory.user("title-admin", "ADMIN_ASSOCIATION", association["id"])

    # Born only by invitation, whoever asks.
    for actor in ("director", "master"):
        response = await _call(
            client, w, actor, "POST", "/officers",
            {"membership_id": w["director"]["membership_id"], "title": "DIRECTOR_JA"},
        )
        assert response.status_code == 422, response.text

    # Nobody of the club edits or closes it: not even who holds it.
    tail = f"/officers/{cargo}"
    # Out of reach it is a cargo like any other: not found.
    for world_, actor, officer_id, status, detail in (
        (w, "secretary", cargo, 403, DIRECTION_ONLY),
        (w, "director", cargo, 403, TITLE_FIXED),
        (w, "ja", cargo, 403, TITLE_FIXED),
        (w, "dir_a", cargo, 404, OFFICER_NOT_FOUND),
        (w, "sec_a", cargo, 404, OFFICER_NOT_FOUND),
        (single, "only", of_single, 403, TITLE_FIXED),
    ):
        path = f"/officers/{officer_id}"
        _refused(await _call(client, world_, actor, "PATCH", path, {"until": "2099-01-01"}),
                 status, detail)
        _refused(await _call(client, world_, actor, "DELETE", path), status, detail)
    assert await _open(cargo) and await _open(of_single)

    page = _ok(await _call(client, w, "director", "GET", "/profile"))
    assert [row["title"] for row in page["officers"]] == ["DIRECTOR_JA"]
    roster = _ok(await _call(client, w, "director", "GET", "/members"))
    titles = {row["membership_id"]: row["officer_titles"] for row in roster}
    assert titles[w["ja"]["membership_id"]] == ["DIRECTOR_JA"]

    # The administration may.
    _ok(await _call(client, w, "admin", "PATCH", tail, {"until": "2099-01-01"}))
    closed = await _call(client, w, "master", "DELETE", tail)
    assert closed.status_code == 204, closed.text


async def test_a_free_text_cargo_is_not_a_title_code(client, factory):
    w = await world(factory, "freetext")
    a1 = w["a1"]["membership_id"]
    for custom in ("DIRECTOR_JA", " director_ja ", "Director", "SUBDIRECTOR", "tesorero", "otro"):
        response = await _call(
            client, w, "director", "POST", "/officers",
            {"membership_id": a1, "title": "OTRO", "custom_title": custom},
        )
        assert response.status_code == 422, (custom, response.text)
    made = await _call(
        client, w, "director", "POST", "/officers",
        {"membership_id": a1, "title": "OTRO", "custom_title": "Director de coro"},
    )
    assert made.status_code == 201, made.text
    tail = f"/officers/{made.json()['id']}"
    renamed = await _call(client, w, "director", "PATCH", tail, {"custom_title": "Director_JA"})
    assert renamed.status_code == 422, renamed.text

    async def titles() -> tuple[list[str], list[str]]:
        roster = _ok(await _call(client, w, "director", "GET", "/members"))
        mine = _ok(await client.get("/api/v1/memberships/me", headers=w["a1"]["headers"]))
        [row] = [row for row in roster if row["membership_id"] == a1]
        return row["officer_titles"], mine["active"]["titles"]

    assert await titles() == (["Director de coro"], ["Director de coro"])
    # One stored before the rule is not read as the code either.
    await execute(
        "UPDATE club_officers SET custom_title = 'DIRECTOR_JA' WHERE id = :id",
        id=uuid.UUID(made.json()["id"]),
    )
    assert await titles() == (["OTRO"], ["OTRO"])


async def test_a_ministry_direction_enters_only_events_of_its_ministry(client, factory):
    w = await world(factory, "events")
    club_id = uuid.UUID(w["club"]["id"])
    organizer = await factory.org("events-assoc", "association")
    rows = await fetch_all("SELECT slug, id FROM ministries")
    ministries = {row["slug"]: row["id"] for row in rows if row["slug"] in TWO}
    async with SessionLocal() as db:
        events = {}
        for slug, ministry_id in ministries.items():
            event = events[slug] = Event(
                id=uuid.uuid4(),
                organization_id=uuid.UUID(organizer["id"]),
                ministry_id=ministry_id,
                name=factory.name(slug),
                slug=f"cw-{uuid.uuid4().hex}",
                starts_on=date(2026, 11, 20),
                ends_on=date(2026, 11, 22),
            )
            db.add(event)
            await db.flush()
            db.add(EventRegistration(id=uuid.uuid4(), event_id=event.id, club_id=club_id))
        await db.flush()

        async def clubs(actor: str, slug: str) -> set[uuid.UUID]:
            person = await db.get(User, uuid.UUID(w[actor]["id"]))
            roles = await event_roles(
                db, person, events[slug], registered_club_ids={club_id}
            )
            bare = await event_roles(db, person, events[slug])
            assert roles.director_club_ids == bare.director_club_ids
            return roles.director_club_ids

        assert await clubs("dir_a", "pathfinders") == set()
        assert await clubs("dir_a", "adventurers") == {club_id}
        for slug in events:
            assert await clubs("director", slug) == {club_id}
        # Nothing of this is kept.
        await db.rollback()
