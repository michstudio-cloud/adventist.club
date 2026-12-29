"""A club's own brand (035_club_sites.sql): `GET`/`PATCH /clubs/{id}/brand`.

Who changes it is who changes the logo (director and the association or above, in scope);
reading it also takes an ACTIVE membership of the club.
`slug` and `published` are sent only by the platform and the structure.
"""
import itertools
import uuid

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import text

from app.db import SessionLocal
from app.services import club_brand
from tests.conftest import fetch_all, fetch_one, module_factory, requires_db

factory = module_factory("clubbrand")

BRAND_FIELDS = (
    "club_id", "slug", "display_name", "short_name", "color", "accent", "font", "scheme",
    "logo_url", "wordmark_url", "icon_url", "cover_url", "share_image_url", "cover_alt",
    "tagline", "contact_email", "published", "updated_at",
)


def _url(club: dict) -> str:
    return f"/api/v1/clubs/{club['id']}/brand"


async def _exec(sql: str, **params) -> None:
    async with SessionLocal() as db:
        await db.execute(text(sql), params)
        await db.commit()


async def _member(factory, label: str, club: dict, role: str = "STUDENT",
                  status: str = "ACTIVE") -> dict:
    user = await factory.user(label, role, club["id"])
    await _exec(
        "INSERT INTO club_memberships (id, user_id, club_id, role, status, source, started_at)"
        " VALUES (gen_random_uuid(), :u, :c, :r, :s, 'ADMIN', now())",
        u=uuid.UUID(user["id"]), c=uuid.UUID(club["id"]), r=role, s=status,
    )
    return user


async def _club(factory, world, label: str) -> tuple[dict, dict]:
    """A fresh club of the module's association, with its director."""
    club = await factory.org(label, "club", world["association"])
    return club, await factory.user(f"{label}-dir", "CLUB_DIRECTOR", club["id"])


async def _audit(club: dict) -> list:
    return await fetch_all(
        "SELECT action, entity_type, user_email, metadata_json FROM audit_log"
        " WHERE entity_id = :id AND action LIKE 'CLUB_BRAND_%' ORDER BY created_at",
        id=club["id"],
    )


async def _row(club: dict):
    return await fetch_one("SELECT * FROM club_brands WHERE club_id = :id",
                           id=uuid.UUID(club["id"]))


@pytest_asyncio.fixture(scope="module")
async def world(factory):
    division = await factory.org("div", "division")
    union = await factory.org("uni", "union", division)
    association = await factory.org("assoc", "association", union)
    other_association = await factory.org("assoc-b", "association", union)
    zone = await factory.org("zona", "zone", association)
    return {
        "association": association,
        "assoc_admin": await factory.user("assoc-admin", "ADMIN_ASSOCIATION", association["id"]),
        "other_admin": await factory.user("assoc-b-admin", "ADMIN_ASSOCIATION",
                                          other_association["id"]),
        "coord": await factory.user("coord", "COORDINATOR_ZONE", zone["id"]),
        "master": await factory.user("master", "MASTER_GC"),
    }


@requires_db
async def test_director_sets_and_reads_the_brand(client, factory, world):
    club, director = await _club(factory, world, "set")
    await _exec("UPDATE organizations SET logo_url = 'https://media.test/clubs/x/logo-1.webp'"
                " WHERE id = :id", id=uuid.UUID(club["id"]))

    saved = await client.patch(
        _url(club), headers=director["headers"],
        json={"color": "#1d4ed8", "display_name": "  Mahanaim  ", "tagline": ""},
    )

    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert set(body) == set(BRAND_FIELDS)
    assert body["club_id"] == club["id"]
    assert body["color"] == "#1D4ED8"
    assert body["display_name"] == "Mahanaim"
    assert body["tagline"] is None
    assert body["short_name"] is None
    assert body["published"] is False
    assert body["font"] == "geist"
    assert body["scheme"] == "auto"
    assert body["logo_url"] == "https://media.test/clubs/x/logo-1.webp"
    # "<prefix> set", slugified and cut at the column's 40 characters.
    assert body["slug"] == f"{factory.prefix}-set"[:40].rstrip("-")

    read = await client.get(_url(club), headers=director["headers"])
    assert read.status_code == 200, read.text
    assert read.json() == body

    row = await _row(club)
    assert (row["color"], row["display_name"], row["tagline"]) == ("#1D4ED8", "Mahanaim", None)
    assert str(row["updated_by"]) == director["id"]

    audit = await _audit(club)
    assert [entry["action"] for entry in audit] == ["CLUB_BRAND_UPDATE"]
    assert audit[0]["entity_type"] == "ORGANIZATION"
    assert audit[0]["user_email"] == director["email"]
    assert sorted(audit[0]["metadata_json"]["changed"]) == ["color", "display_name", "slug"]


@requires_db
async def test_a_patch_that_changes_nothing_leaves_no_trace(client, factory, world):
    club, director = await _club(factory, world, "same")
    first = await client.patch(_url(club), headers=director["headers"], json={"color": "#111111"})
    assert first.status_code == 200, first.text

    again = await client.patch(_url(club), headers=world["master"]["headers"],
                               json={"color": "#111111", "font": None, "published": False})

    assert again.status_code == 200, again.text
    assert again.json() == first.json()
    assert len(await _audit(club)) == 1


@requires_db
async def test_an_empty_patch_creates_the_row_and_audits_it(client, factory, world):
    club, director = await _club(factory, world, "empty")

    created = await client.patch(_url(club), headers=director["headers"], json={})

    assert created.status_code == 200, created.text
    audit = await _audit(club)
    assert [entry["metadata_json"]["changed"] for entry in audit] == [["slug"]]


@requires_db
async def test_who_may_change_it(client, factory, world):
    club, _ = await _club(factory, world, "who")
    _, other_director = await _club(factory, world, "who-other")
    secretary = await _member(factory, "who-sec", club, "CLUB_SECRETARY")
    student = await _member(factory, "who-stu", club)
    patch = {"color": "#222222"}

    assert (await client.patch(_url(club), json=patch)).status_code == 401
    for user in (secretary, other_director, student, world["coord"], world["other_admin"]):
        refused = await client.patch(_url(club), headers=user["headers"], json=patch)
        assert refused.status_code == 403, refused.text
        assert refused.json()["detail"] == "club_logo_forbidden"
    assert await _row(club) is None
    assert await _audit(club) == []

    for user in (world["assoc_admin"], world["master"]):
        allowed = await client.patch(_url(club), headers=user["headers"], json=patch)
        assert allowed.status_code == 200, allowed.text

    unknown = await client.patch(f"/api/v1/clubs/{uuid.uuid4()}/brand",
                                 headers=world["master"]["headers"], json=patch)
    assert unknown.status_code == 404
    not_a_club = await client.patch(_url(world["association"]),
                                    headers=world["master"]["headers"], json=patch)
    assert not_a_club.status_code == 404


@requires_db
async def test_members_read_outsiders_do_not(client, factory, world):
    club, director = await _club(factory, world, "read")
    member = await _member(factory, "read-member", club)
    pending = await _member(factory, "read-pending", club, status="PENDING_APPROVAL")
    outsider = await factory.user("read-outsider")
    second_club, _ = await _club(factory, world, "read-second")
    neighbour = await _member(factory, "read-neighbour", second_club)

    assert (await client.get(_url(club))).status_code == 401

    for user in (member, director):
        missing = await client.get(_url(club), headers=user["headers"])
        assert missing.status_code == 404, missing.text
        assert missing.json()["detail"] == "club_brand_not_set"
    assert await _row(club) is None  # reading creates nothing

    saved = await client.patch(_url(club), headers=director["headers"], json={"color": "#333333"})
    assert saved.status_code == 200, saved.text

    for user in (member, director, world["assoc_admin"], world["master"]):
        read = await client.get(_url(club), headers=user["headers"])
        assert read.status_code == 200, read.text
        assert read.json()["color"] == "#333333"
    for user in (outsider, pending, neighbour, world["other_admin"]):
        refused = await client.get(_url(club), headers=user["headers"])
        assert refused.status_code == 403, refused.text
        assert refused.json()["detail"] == "club_brand_forbidden"


@requires_db
async def test_validation(client, factory, world):
    club, _ = await _club(factory, world, "valid")
    other, _ = await _club(factory, world, "valid-other")
    taken = f"taken-{uuid.uuid4().hex[:10]}"
    owned = await client.patch(_url(other), headers=world["master"]["headers"], json={"slug": taken})
    assert owned.status_code == 200, owned.text
    assert owned.json()["slug"] == taken

    async def send(body):
        return await client.patch(_url(club), headers=world["master"]["headers"], json=body)

    for body in (
        {"color": "azul"},
        {"accent": "#fff"},
        {"color": 5},
        {"font": "comic"},
        {"scheme": "sepia"},
        {"short_name": "x" * 13},
        {"display_name": "x" * 81},
        {"cover_alt": "x" * 161},
        {"tagline": "x" * 161},
        {"tagline": "uno\ndos"},
        {"display_name": "nul\u0000"},
        {"contact_email": "no-es-correo"},
        {"icon_url": "https://x"},
        {"club_id": str(uuid.uuid4())},
    ):
        refused = await send(body)
        assert refused.status_code == 422, (body, refused.text)

    for slug in ("Mi Club", "ab", "-abc", "abc-", "a" * 41, "ñandú", "", None):
        refused = await send({"slug": slug})
        assert refused.status_code == 422, (slug, refused.text)
        assert refused.json()["detail"] == "club_brand_slug_invalid", slug

    for slug in ("admin", "www", "guias-mayores", "Preview"):
        refused = await send({"slug": slug})
        assert refused.status_code == 422, (slug, refused.text)
        assert refused.json()["detail"] == "club_brand_slug_reserved", slug

    repeated = await send({"slug": taken})
    assert repeated.status_code == 409, repeated.text
    assert repeated.json()["detail"] == "club_brand_slug_taken"

    # None of the refusals created the club's row.
    assert await _row(club) is None
    assert await _audit(club) == []

    # The limits are counted after trimming, and the slug is lower-cased.
    mine = f"MINE-{uuid.uuid4().hex[:10]}"
    accepted = await send({
        "slug": f"  {mine}  ", "short_name": f"  {'x' * 12}  ", "font": "lora",
        "scheme": "dark", "contact_email": "club@example.com",
    })
    assert accepted.status_code == 200, accepted.text
    body = accepted.json()
    assert (body["slug"], body["short_name"], body["font"], body["scheme"], body["contact_email"]) == (
        mine.lower(), "x" * 12, "lora", "dark", "club@example.com")

    # NOT NULL columns with a default go back to it.
    reset = await send({"font": None, "scheme": None})
    assert reset.status_code == 200, reset.text
    assert (reset.json()["font"], reset.json()["scheme"]) == ("geist", "auto")


@requires_db
async def test_publish_needs_a_colour(client, factory, world):
    club, _ = await _club(factory, world, "pub")

    async def send(body):
        return await client.patch(_url(club), headers=world["master"]["headers"], json=body)

    refused = await send({"published": True})
    assert refused.status_code == 422, refused.text
    assert refused.json()["detail"] == "club_brand_color_required"
    assert await _row(club) is None

    published = await send({"published": True, "color": "#000000"})
    assert published.status_code == 200, published.text
    assert published.json()["published"] is True
    assert [entry["action"] for entry in await _audit(club)] == ["CLUB_BRAND_PUBLISH"]

    cleared = await send({"color": None})
    assert cleared.status_code == 422, cleared.text
    assert cleared.json()["detail"] == "club_brand_color_required"
    assert (await _row(club))["color"] == "#000000"

    hidden = await send({"published": False})
    assert hidden.status_code == 200, hidden.text
    assert hidden.json()["published"] is False
    assert [entry["action"] for entry in await _audit(club)] == [
        "CLUB_BRAND_PUBLISH", "CLUB_BRAND_UNPUBLISH"]


@requires_db
async def test_null_clears_and_absent_keeps(client, factory, world):
    club, director = await _club(factory, world, "null")

    async def send(body):
        response = await client.patch(_url(club), headers=director["headers"], json=body)
        assert response.status_code == 200, response.text
        return response.json()

    first = await send({"accent": "#f59e0b"})
    assert first["accent"] == "#F59E0B"
    second = await send({"tagline": "x"})
    assert (second["accent"], second["tagline"]) == ("#F59E0B", "x")
    third = await send({"accent": None})
    assert (third["accent"], third["tagline"]) == (None, "x")
    assert third["updated_at"] > second["updated_at"]


@requires_db
async def test_a_derived_slug_that_is_taken_gets_a_number(client, factory, world):
    # Two clubs with the same (long) name: the number has to fit in 40 characters.
    first, first_director = await _club(factory, world, "twin")
    second = await factory.org("twin", "club", world["association"])

    one = await client.patch(_url(first), headers=first_director["headers"], json={})
    two = await client.patch(_url(second), headers=world["master"]["headers"], json={})

    assert one.status_code == 200, one.text
    assert two.status_code == 200, two.text
    base = f"{factory.prefix}-twin"
    assert one.json()["slug"] == base[:40].rstrip("-")
    assert two.json()["slug"] == base[:38].rstrip("-") + "-2"


@requires_db
async def test_the_director_does_not_publish_or_rename(client, factory, world):
    club, director = await _club(factory, world, "reserved")
    saved = await client.patch(_url(club), headers=director["headers"], json={"color": "#000000"})
    assert saved.status_code == 200, saved.text
    before, audit = await _row(club), await _audit(club)

    for body in (
        {"published": False, "color": "#112233"},  # `published` already is false
        {"published": True},
        {"slug": "otro-nombre"},
        {"slug": before["slug"], "color": "#112233"},
    ):
        refused = await client.patch(_url(club), headers=director["headers"], json=body)
        assert refused.status_code == 403, (body, refused.text)
        assert refused.json()["detail"] == "club_brand_field_forbidden", body

    assert await _row(club) == before
    assert await _audit(club) == audit


@requires_db
async def test_the_director_still_edits_the_rest(client, factory, world):
    club, director = await _club(factory, world, "rest")

    saved = await client.patch(
        _url(club), headers=director["headers"],
        json={"color": "#112233", "tagline": "Siempre listos", "font": "lora"})

    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert (body["color"], body["tagline"], body["font"]) == ("#112233", "Siempre listos", "lora")


@requires_db
async def test_the_platform_still_can(client, factory, world):
    club, _ = await _club(factory, world, "platform")

    for user, published in ((world["master"], True), (world["assoc_admin"], False)):
        slug = f"platform-{uuid.uuid4().hex[:10]}"
        saved = await client.patch(
            _url(club), headers=user["headers"],
            json={"color": "#112233", "published": published, "slug": slug})
        assert saved.status_code == 200, saved.text
        assert (saved.json()["published"], saved.json()["slug"]) == (published, slug)


# ----------------------------------------------------------------------------
# No database
# ----------------------------------------------------------------------------
def _first(name: str) -> str:
    return next(club_brand.slug_candidates(name))


def test_slug_from_names():
    assert _first("Club Mahanaim") == "mahanaim"
    assert _first("Orión Ñandú") == "orion-nandu"
    assert _first("Admin") == "admin-2"
    assert _first("Club Admin") == "admin-2"
    for name in ("***", "Ñu", "A", "", "Club", "x" * 80, "abc " * 30):
        slug = _first(name)
        assert club_brand.clean_slug(slug) == slug, name


@pytest.mark.parametrize("slug", ["xn--maana-pta", "XN--abc", "ab--cd"])
def test_a_slug_is_never_punycode(slug):
    with pytest.raises(HTTPException) as refused:
        club_brand.clean_slug(slug)
    assert (refused.value.status_code, refused.value.detail) == (422, "club_brand_slug_invalid")


def test_a_derived_slug_is_never_punycode():
    assert club_brand.clean_slug("abc--d") == "abc--d"  # only positions 3 and 4 make a label ACE
    for name in ("xn--maana-pta", "ab--cd", "Club xn--abc", "ab  --  cd", "xn--" + "a" * 60):
        for slug in itertools.islice(club_brand.slug_candidates(name), 3):
            assert "--" not in slug, (name, slug)
            assert club_brand.clean_slug(slug) == slug, name


def test_public_names_are_never_empty():
    from app.models import ClubBrand, Organization

    club = Organization(name="Club Mahanaim del Norte")
    assert club_brand.public_name(club, ClubBrand()) == "Club Mahanaim del Norte"
    assert club_brand.public_short_name(club, ClubBrand()) == "Club Mahanai"
    named = ClubBrand(display_name="Mahanaim del Norte", short_name="Mahanaim")
    assert club_brand.public_name(club, named) == "Mahanaim del Norte"
    assert club_brand.public_short_name(club, named) == "Mahanaim"
