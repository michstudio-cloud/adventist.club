"""`GET /api/v1/sites/resolve` (domain -> the club's brand) and the trusted `X-Site-Host`.

`club_sites.host` is unique across the whole database, so every host here carries the run.
"""
import uuid

import bcrypt
import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import text
from starlette.requests import Request

from app import security
from app.config import settings
from app.db import SessionLocal
from app.rate_limit import PROXY_AUTH_HEADER, limiter, reset_account_limits
from app.schemas.ministry import MinistryRef
from app.services import club_sites, ministries, site_context
from tests.conftest import module_factory, requires_db
from tests.join_helpers import club_with

factory = module_factory("siteresolve")

RESOLVE = "/api/v1/sites/resolve"
SECRET = "s" * 40
OLD_BODY_FIELDS = {
    "club", "ministry", "slug", "host", "requested_host", "is_canonical", "preview", "version",
    "brand", "ministries", "accepts_requests",
}
SURFACE_FIELDS = {"surface", "surfaces", "session_domain"}
BODY_FIELDS = OLD_BODY_FIELDS | SURFACE_FIELDS
BRAND_FIELDS = {
    "name", "short_name", "color", "accent", "font", "scheme", "logo_url", "wordmark_url",
    "icon_url", "cover_url", "share_image_url", "cover_alt", "tagline", "contact_email",
}
FOUND = "public, max-age=60"
MISSING = "public, max-age=15"
PREVIEW = "no-store"  # every answer to `?slug=`


@pytest.fixture
def with_secret(monkeypatch):
    monkeypatch.setattr(settings, "PROXY_SHARED_SECRET", SECRET)


@pytest.fixture
def limits_on(monkeypatch):
    """As in test_rate_limit.py: the limiter on with empty buckets, and off again after."""
    monkeypatch.setattr(security, "_DUMMY_HASH",
                        bcrypt.hashpw(b"x", bcrypt.gensalt(rounds=4)).decode())
    limiter.reset()
    reset_account_limits()
    limiter.enabled = True
    yield
    limiter.enabled = False
    limiter.reset()
    reset_account_limits()


@pytest_asyncio.fixture(scope="module")
async def world(factory):
    division = await factory.org("div", "division")
    union = await factory.org("uni", "union", division)
    association = await factory.org("assoc", "association", union)
    return {
        "association": association,
        "master": await factory.user("master", "MASTER_GC"),
    }


def _host(factory, label: str) -> str:
    return f"{factory.prefix}-{label}.example".lower()


async def _sql(statement: str, **params) -> None:
    async with SessionLocal() as db:
        await db.execute(text(statement), params)
        await db.commit()


async def _brand(client, world, club: dict, **body) -> dict:
    response = await client.patch(f"/api/v1/clubs/{club['id']}/brand",
                                  headers=world["master"]["headers"], json=body)
    assert response.status_code == 200, response.text
    return response.json()


async def _site(client, world, club: dict, host: str, activate: bool = True) -> dict:
    headers = world["master"]["headers"]
    response = await client.post(f"/api/v1/clubs/{club['id']}/sites", headers=headers,
                                 json={"host": host})
    assert response.status_code == 201, response.text
    site = response.json()
    if activate:
        response = await client.patch(f"/api/v1/club-sites/{site['id']}", headers=headers,
                                      json={"status": "active"})
        assert response.status_code == 200, response.text
        site = response.json()
    return site


async def _live_club(client, factory, world, label: str, **brand) -> tuple[dict, str]:
    """A published club with one active host."""
    club = await factory.org(label, "club", world["association"])
    return club, await _publish(client, factory, world, club, label, **brand)


async def _publish(client, factory, world, club: dict, label: str, **brand) -> str:
    """Publish the brand of an existing club and give it one active host."""
    await _brand(client, world, club, color="#1D4ED8", published=True, **brand)
    host = _host(factory, label)
    await _site(client, world, club, host)
    return host


async def _close_requests(club: dict) -> None:
    await _sql("UPDATE organizations SET metadata_json ="
               " '{\"profile\": {\"accepts_requests\": false}}' WHERE id = :id",
               id=uuid.UUID(club["id"]))


async def _space(client, world, club: dict, door: str, surface: str,
                 activate: bool = True) -> dict:
    """A space of the club: `<surface>.<door>`."""
    headers = world["master"]["headers"]
    response = await client.post(f"/api/v1/clubs/{club['id']}/sites", headers=headers,
                                 json={"host": f"{surface}.{door}", "surface": surface})
    assert response.status_code == 201, response.text
    site = response.json()
    return await _set_status(client, world, site, "active") if activate else site


async def _set_status(client, world, site: dict, value: str) -> dict:
    response = await client.patch(f"/api/v1/club-sites/{site['id']}",
                                  headers=world["master"]["headers"], json={"status": value})
    assert response.status_code == 200, response.text
    return response.json()


async def _resolved(client, host: str) -> dict:
    response = await client.get(RESOLVE, params={"host": host})
    assert response.status_code == 200, response.text
    return response.json()


def _not_found(response, cache: str = MISSING) -> None:
    assert response.status_code == 404, response.text
    assert response.json() == {"detail": "site_not_found"}
    assert response.headers["cache-control"] == cache
    assert "etag" not in response.headers


@requires_db
async def test_active_and_published_resolves(client, factory, world):
    club, primary = await _live_club(client, factory, world, "ok")
    secondary = _host(factory, "ok-www")
    await _site(client, world, club, secondary)

    response = await client.get(RESOLVE, params={"host": secondary})
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == BODY_FIELDS
    assert set(body["brand"]) == BRAND_FIELDS
    name = factory.name("ok")
    assert body["club"] == {"id": club["id"], "name": name}
    assert body["ministry"] is None
    assert (body["host"], body["requested_host"], body["is_canonical"], body["preview"]) == (
        primary, secondary, False, False)
    assert body["brand"] == {
        "name": name, "short_name": name[:12].strip(), "color": "#1D4ED8", "accent": None,
        "font": "geist", "scheme": "auto", "logo_url": None, "wordmark_url": None,
        "icon_url": None, "cover_url": None, "share_image_url": None, "cover_alt": None,
        "tagline": None, "contact_email": None,
    }
    assert len(body["version"]) == 16
    int(body["version"], 16)
    assert response.headers["etag"] == f'"{body["version"]}"'
    assert response.headers["cache-control"] == FOUND

    canonical = (await client.get(RESOLVE, params={"host": primary})).json()
    assert (canonical["host"], canonical["requested_host"], canonical["is_canonical"]) == (
        primary, primary, True)


@requires_db
async def test_brand_values_and_ministry(client, factory, world):
    club, host = await _live_club(
        client, factory, world, "full", display_name="Mahanaim", short_name="Mahanaim",
        accent="#F59E0B", font="lora", scheme="dark", tagline="Siempre listos",
        cover_alt="El club", contact_email="hola@example.org")
    logo = f"https://media.example/clubs/{club['id']}/logo-0123456789abcdef.webp"
    await _sql("UPDATE organizations SET logo_url = :logo,"
               " metadata_json = '{\"ministry\": \"pathfinders\"}' WHERE id = :id",
               logo=logo, id=uuid.UUID(club["id"]))

    body = (await client.get(RESOLVE, params={"host": host})).json()
    assert set(body["ministry"]) == {"id", "slug", "name"}
    assert body["ministry"]["slug"] == "pathfinders"
    assert body["brand"] == {
        "name": "Mahanaim", "short_name": "Mahanaim", "color": "#1D4ED8", "accent": "#F59E0B",
        "font": "lora", "scheme": "dark", "logo_url": logo, "wordmark_url": None,
        "icon_url": None, "cover_url": None, "share_image_url": None, "cover_alt": "El club",
        "tagline": "Siempre listos", "contact_email": "hola@example.org",
    }


@requires_db
async def test_never_leaks_club_data(client, factory, world):
    club = await club_with(factory, "leak", ["pathfinders"], world["association"])
    host = await _publish(client, factory, world, club, "leak")
    await _sql("UPDATE organizations SET metadata_json ="
               " '{\"profile\": {\"accepts_requests\": true, \"about\": \"PERFIL-SECRETO\"}}'"
               " WHERE id = :id", id=uuid.UUID(club["id"]))
    private = {
        "address": "Calle Secreta 123", "city": "Ciudadoculta", "state": "Provinciaoculta",
        "country": "Paisoculto", "maps_url": "https://maps.example/secreto",
        "place_id": "place-secreto", "code": "CODIGO-SECRETO",
    }
    await _sql(
        "UPDATE organizations SET address = :address, city = :city, state = :state,"
        " country = :country, maps_url = :maps_url, place_id = :place_id, code = :code,"
        " latitude = 18.987654, longitude = -69.123456 WHERE id = :id",
        id=uuid.UUID(club["id"]), **private)

    response = await client.get(RESOLVE, params={"host": host})
    assert response.status_code == 200, response.text
    for key in (*private, "latitude", "longitude", "published", "updated_by", "path"):
        assert f'"{key}"' not in response.text, key
    for value in (*private.values(), "18.987654", "69.123456", world["association"]["id"],
                  "PERFIL-SECRETO", club["director"]["id"]):
        assert value not in response.text, value
    body = response.json()
    assert set(body) == BODY_FIELDS
    assert set(body["club"]) == {"id", "name"}
    assert [set(ref) for ref in body["ministries"]] == [{"id", "slug", "name"}]


def test_sorted_refs():
    slugs = ["youth", "zz-one", "master-guides", "pathfinders", "aa-two", "adventurers"]
    names = {"zz-one": "Alfa", "aa-two": "Beta"}
    refs = [MinistryRef(id=slug, slug=slug, name=names.get(slug, slug)) for slug in slugs]
    assert [ref.slug for ref in ministries.sorted_refs(refs)] == [
        "pathfinders", "adventurers", "master-guides", "youth", "zz-one", "aa-two"]


@requires_db
async def test_ministries_and_requests(client, factory, world):
    club = await club_with(factory, "three", ["master-guides", "pathfinders", "adventurers"],
                           world["association"])
    host = await _publish(client, factory, world, club, "three")
    body = (await client.get(RESOLVE, params={"host": host})).json()
    assert [ref["slug"] for ref in body["ministries"]] == [
        "pathfinders", "adventurers", "master-guides"]
    assert body["ministry"]["slug"] == "master-guides"  # still the principal one
    assert body["ministry"] in body["ministries"]
    assert body["accepts_requests"] is True

    _, bare = await _live_club(client, factory, world, "bare")
    body = (await client.get(RESOLVE, params={"host": bare})).json()
    assert (body["ministry"], body["ministries"], body["accepts_requests"]) == (None, [], True)


@requires_db
async def test_the_version_follows_them(client, factory, world):
    club = await club_with(factory, "follow", ["pathfinders"], world["association"])
    host = await _publish(client, factory, world, club, "follow")

    async def ask(etag: str = ""):
        return await client.get(RESOLVE, params={"host": host},
                                headers={"If-None-Match": etag})

    async def changed(previous):
        response = await ask(previous.headers["etag"])
        assert response.status_code == 200, response.text
        assert response.json()["version"] != previous.json()["version"]
        assert response.headers["etag"] != previous.headers["etag"]
        return response

    first = await ask()
    assert (await ask(first.headers["etag"])).status_code == 304

    await _close_requests(club)
    closed = await changed(first)
    assert closed.json()["accepts_requests"] is False

    await _sql("INSERT INTO organization_ministries (organization_id, ministry_id)"
               " SELECT :id, id FROM ministries WHERE slug = 'adventurers'",
               id=uuid.UUID(club["id"]))
    added = await changed(closed)
    assert [ref["slug"] for ref in added.json()["ministries"]] == ["pathfinders", "adventurers"]
    assert (await ask(added.headers["etag"])).status_code == 304


@requires_db
async def test_a_pending_club_takes_no_requests(client, factory, world):
    club, host = await _live_club(client, factory, world, "waiting")
    await _sql("UPDATE organizations SET status = 'pending' WHERE id = :id",
               id=uuid.UUID(club["id"]))
    response = await client.get(RESOLVE, params={"host": host})
    assert response.status_code == 200, response.text
    assert response.json()["accepts_requests"] is False


@requires_db
@pytest.mark.parametrize("case", ["unknown_host", "pending_site", "disabled_site",
                                  "unpublished_brand", "no_brand", "inactive_club",
                                  "garbage_host"])
async def test_everything_else_is_404(client, factory, world, case):
    label = f"no-{case}".replace("_", "-")
    host = _host(factory, label)
    club = await factory.org(label, "club", world["association"])
    if case != "no_brand":
        await _brand(client, world, club, color="#1D4ED8", published=case != "unpublished_brand")
    if case not in ("unknown_host", "garbage_host"):
        site = await _site(client, world, club, host, activate=case != "pending_site")
        if case == "disabled_site":
            response = await client.patch(f"/api/v1/club-sites/{site['id']}",
                                          headers=world["master"]["headers"],
                                          json={"status": "disabled"})
            assert response.status_code == 200, response.text
    if case == "inactive_club":
        await _sql("UPDATE organizations SET status = 'inactive' WHERE id = :id",
                   id=uuid.UUID(club["id"]))
    if case == "garbage_host":
        host = "no es un dominio"

    _not_found(await client.get(RESOLVE, params={"host": host}))


@requires_db
async def test_one_of_host_or_slug(client):
    for params in ({}, {"host": "a.example", "slug": "abc"}):
        response = await client.get(RESOLVE, params=params)
        assert response.status_code == 422, response.text
        assert response.json() == {"detail": "club_site_query_invalid"}
    for host in ("", "10.0.0.1", "localhost", "a" * 3000 + ".org", "a.org\x00"):
        _not_found(await client.get(RESOLVE, params={"host": host}))


@requires_db
async def test_host_is_normalized(client, factory, world):
    _, host = await _live_club(client, factory, world, "norm")
    response = await client.get(RESOLVE, params={"host": f"{host.upper()}."})
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["host"], body["requested_host"], body["is_canonical"]) == (host, host, True)
    assert body == (await client.get(RESOLVE, params={"host": host})).json()


@requires_db
async def test_etag(client, factory, world):
    club, host = await _live_club(client, factory, world, "etag")
    first = await client.get(RESOLVE, params={"host": host})
    etag = first.headers["etag"]

    for header in (etag, f"W/{etag}", f'"other", {etag}', f'W/"other" , W/{etag}'):
        cached = await client.get(RESOLVE, params={"host": host},
                                  headers={"If-None-Match": header})
        assert (cached.status_code, cached.content) == (304, b""), header
        assert cached.headers["etag"] == etag
        assert cached.headers["cache-control"] == FOUND
    for header in ('"other"', etag.strip('"'), ""):
        fresh = await client.get(RESOLVE, params={"host": host},
                                 headers={"If-None-Match": header})
        assert fresh.status_code == 200, header

    await _brand(client, world, club, tagline="Nuevo lema")
    changed = await client.get(RESOLVE, params={"host": host}, headers={"If-None-Match": etag})
    assert changed.status_code == 200, changed.text
    assert changed.headers["etag"] != etag
    assert changed.json()["brand"]["tagline"] == "Nuevo lema"


@requires_db
async def test_slug_needs_the_app(client, factory, world, monkeypatch):
    club = await factory.org("prev", "club", world["association"])
    slug = (await _brand(client, world, club, display_name="Vista previa"))["slug"]
    trusted = {PROXY_AUTH_HEADER: SECRET}

    async def ask(value: str = slug, headers: dict | None = None):
        return await client.get(RESOLVE, params={"slug": value}, headers=headers or {})

    _not_found(await ask(headers=trusted), PREVIEW)  # no secret configured
    monkeypatch.setattr(settings, "PROXY_SHARED_SECRET", SECRET)
    _not_found(await ask(), PREVIEW)
    _not_found(await ask(headers={PROXY_AUTH_HEADER: "x" * 40}), PREVIEW)
    for value in (f"{slug}-nope", "", "a\x00b", "admin", "x" * 3000):
        _not_found(await ask(value, trusted), PREVIEW)

    response = await ask(f" {slug.upper()} ", trusted)
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == BODY_FIELDS
    assert set(body["brand"]) == BRAND_FIELDS
    assert (body["preview"], body["host"], body["requested_host"], body["is_canonical"],
            body["slug"]) == (True, "", "", True, slug)
    assert body["brand"]["color"] is None
    assert body["brand"]["name"] == "Vista previa"
    assert response.headers["cache-control"] == PREVIEW
    assert "etag" not in response.headers
    # `If-None-Match` means nothing here: always the full answer.
    for sent in (f'"{body["version"]}"', f'W/"{body["version"]}"', "*"):
        again = await ask(headers={**trusted, "If-None-Match": sent})
        assert (again.status_code, again.json()) == (200, body), sent
        assert again.headers["cache-control"] == PREVIEW
        assert "etag" not in again.headers

    # A pending domain does not count; the active primary one does.
    host = _host(factory, "prev")
    site = await _site(client, world, club, host, activate=False)
    assert (await ask(headers=trusted)).json()["host"] == ""
    activated = await client.patch(f"/api/v1/club-sites/{site['id']}",
                                   headers=world["master"]["headers"], json={"status": "active"})
    assert activated.status_code == 200, activated.text
    body = (await ask(headers=trusted)).json()
    assert (body["host"], body["requested_host"], body["is_canonical"]) == (host, "", True)

    await _sql("UPDATE organizations SET status = 'inactive' WHERE id = :id",
               id=uuid.UUID(club["id"]))
    _not_found(await ask(headers=trusted), PREVIEW)


def test_oversized_host_is_refused_before_idna():
    """The punycode codec is quadratic on a long label, and anyone may send one here. Soft
    hyphens vanish in IDNA, so without the cap this input would be accepted after encoding."""
    assert club_sites.clean_host("https://" + "a" * 63 + ".org:443/") == "a" * 63 + ".org"
    with pytest.raises(HTTPException) as refused:
        club_sites.clean_host("\u00ad" * 600 + "a.org")
    assert refused.value.detail == "club_site_host_invalid"


def _request(headers: dict[str, str]) -> Request:
    raw = [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in headers.items()]
    return Request({"type": "http", "method": "GET", "path": "/", "headers": raw,
                    "client": ("10.0.0.5", 1234)})


async def test_trusted_site_host(monkeypatch):
    assert site_context.SITE_HOST_HEADER == "x-site-host"

    def ask(value: str | None = "WWW.Example-Club.ORG.", secret: str | None = SECRET):
        headers = {} if value is None else {"X-Site-Host": value}
        if secret is not None:
            headers[PROXY_AUTH_HEADER] = secret
        return site_context.trusted_site_host(_request(headers))

    monkeypatch.setattr(settings, "PROXY_SHARED_SECRET", None)
    assert ask() is None
    monkeypatch.setattr(settings, "PROXY_SHARED_SECRET", SECRET)
    assert ask(secret=None) is None
    assert ask(secret="x" * 40) is None
    assert ask() == "www.example-club.org"
    for value in (None, "", "no es un dominio", "10.0.0.1", "a" * 70 + ".org", "\xff.\xfe", ".."):
        assert ask(value) is None, value


@requires_db
async def test_request_site(client, factory, world, with_secret):
    club, host = await _live_club(client, factory, world, "req")
    async with SessionLocal() as db:
        resolved = await site_context.request_site(
            _request({"X-Site-Host": host, PROXY_AUTH_HEADER: SECRET}), db)
        assert (str(resolved.club.id), resolved.site.host, resolved.canonical_host) == (
            club["id"], host, host)
        assert await site_context.request_site(_request({"X-Site-Host": host}), db) is None


@requires_db
async def test_limit_only_for_strangers(client, factory, world, with_secret, limits_on):
    _, host = await _live_club(client, factory, world, "limit")
    for attempt in range(30):
        response = await client.get(RESOLVE, params={"host": host})
        assert response.status_code == 200, (attempt, response.text)
    refused = await client.get(RESOLVE, params={"host": host})
    assert refused.status_code == 429, refused.text
    assert int(refused.headers["retry-after"]) > 0

    for attempt in range(40):
        response = await client.get(RESOLVE, params={"host": host},
                                    headers={PROXY_AUTH_HEADER: SECRET})
        assert response.status_code == 200, (attempt, response.text)


# ----------------------------------------------------------------------------
# The two spaces: `admin.` and `dash.` of the club's own domain
# ----------------------------------------------------------------------------
@requires_db
async def test_a_club_without_spaces_answers_as_before(client, factory, world):
    club, door = await _live_club(client, factory, world, "plain")
    secondary = _host(factory, "plain-www")
    await _site(client, world, club, secondary)

    body = await _resolved(client, door)
    assert set(body) == OLD_BODY_FIELDS | {"surface", "surfaces", "session_domain"}
    assert (body["surface"], body["session_domain"]) == ("door", None)
    assert body["surfaces"] == {"door": door, "admin": None, "dash": None}
    assert body["is_canonical"] is True

    other = await _resolved(client, secondary)
    assert (other["surface"], other["is_canonical"], other["host"]) == ("door", False, door)


@requires_db
async def test_a_space_resolves_to_its_club(client, factory, world):
    club, door = await _live_club(client, factory, world, "space")
    await _space(client, world, club, door, "admin")

    body = await _resolved(client, f"admin.{door}")

    assert body["club"]["id"] == club["id"]
    assert (body["surface"], body["host"], body["requested_host"], body["is_canonical"],
            body["session_domain"]) == ("admin", door, f"admin.{door}", True, door)
    assert body["surfaces"] == {"door": door, "admin": f"admin.{door}", "dash": None}


@requires_db
async def test_the_door_learns_its_spaces(client, factory, world):
    club, door = await _live_club(client, factory, world, "learns")
    before = await _resolved(client, door)

    await _space(client, world, club, door, "admin")
    await _space(client, world, club, door, "dash")
    after = await _resolved(client, door)

    assert after["surfaces"] == {"door": door, "admin": f"admin.{door}", "dash": f"dash.{door}"}
    assert (after["surface"], after["session_domain"]) == ("door", door)
    assert after["version"] != before["version"]


@requires_db
async def test_a_secondary_door_with_spaces(client, factory, world):
    club, door = await _live_club(client, factory, world, "second")
    secondary = _host(factory, "second-other")
    await _site(client, world, club, secondary)
    await _space(client, world, club, door, "admin")

    body = await _resolved(client, secondary)

    assert (body["surface"], body["is_canonical"], body["host"], body["session_domain"]) == (
        "door", False, door, door)
    assert body["surfaces"] == {"door": door, "admin": f"admin.{door}", "dash": None}


@requires_db
async def test_a_platform_primary_never_shares_a_session(client, factory, world):
    club = await factory.org("platform", "club", world["association"])
    await _brand(client, world, club, color="#1D4ED8", published=True)
    door = _host(factory, "platform")
    # The service refuses a space under a platform address: the rows on their own.
    for host, kind, surface in ((door, "platform", "door"), (f"admin.{door}", "custom", "admin")):
        await _sql("INSERT INTO club_sites (club_id, host, kind, surface, status, is_primary,"
                   " activated_at) VALUES (:club, :host, :kind, :surface, 'active', :primary,"
                   " now())",
                   club=uuid.UUID(club["id"]), host=host, kind=kind, surface=surface,
                   primary=surface == "door")

    for host in (door, f"admin.{door}"):
        body = await _resolved(client, host)
        assert body["surfaces"]["admin"] == f"admin.{door}"
        assert body["session_domain"] is None


@requires_db
async def test_a_pending_or_disabled_space_does_not_resolve(client, factory, world):
    club, door = await _live_club(client, factory, world, "off")
    await _space(client, world, club, door, "admin", activate=False)
    dash = await _space(client, world, club, door, "dash")
    await _set_status(client, world, dash, "disabled")

    for host in (f"admin.{door}", f"dash.{door}"):
        _not_found(await client.get(RESOLVE, params={"host": host}))
    body = await _resolved(client, door)
    assert body["surfaces"] == {"door": door, "admin": None, "dash": None}
    assert body["session_domain"] is None


@requires_db
async def test_no_session_domain_once_the_spaces_are_off(client, factory, world):
    club, door = await _live_club(client, factory, world, "back")
    spaces = [await _space(client, world, club, door, surface) for surface in ("admin", "dash")]
    assert (await _resolved(client, door))["session_domain"] == door

    for space in spaces:
        await _set_status(client, world, space, "disabled")

    assert (await _resolved(client, door))["session_domain"] is None


@requires_db
async def test_a_preview_has_no_spaces(client, factory, world, with_secret):
    club, door = await _live_club(client, factory, world, "peek")
    slug = (await _resolved(client, door))["slug"]
    await _space(client, world, club, door, "admin")

    response = await client.get(RESOLVE, params={"slug": slug},
                                headers={PROXY_AUTH_HEADER: SECRET})

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["surface"], body["session_domain"], body["host"], body["is_canonical"]) == (
        "door", None, door, True)
    assert body["surfaces"] == {"door": door, "admin": None, "dash": None}
