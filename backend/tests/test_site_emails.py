"""The access e-mails of a club's own site: its name, its logo and links back to its domain.

The five of them: verification, password reset, welcome, club invitation and guardian consent.
The first three follow the site the request came from (`X-Site-Host`, believed only from the web
app's server); the last two follow the club's primary domain.

`club_sites.host` is unique across the whole database, so every host here carries the run.
"""
import uuid
from types import SimpleNamespace
from urllib.parse import unquote

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import text

from app.config import settings
from app.db import SessionLocal
from app.rate_limit import PROXY_AUTH_HEADER
from app.services import club_sites, org_invitations, site_context
from app.services import email as email_service
from tests.conftest import DEFAULT_PASSWORD, fetch_one, module_factory, requires_db

factory = module_factory("siteemail")

AUTH = "/api/v1/auth"
CLUBS = "/api/v1/clubs"
SECRET = "s" * 40
NAME = "Mahanaim"
MINOR_BIRTH_DATE = "2014-05-04"
BRAND = email_service.EmailBrand(name=NAME, origin="https://clubmahanaim.org")


@pytest.fixture(autouse=True)
def _site_settings(monkeypatch):
    monkeypatch.setattr(settings, "PROXY_SHARED_SECRET", SECRET)
    club_sites.forget_hosts()
    yield
    club_sites.forget_hosts()


@pytest.fixture
def sent(monkeypatch):
    """Every access e-mail, captured instead of sent."""
    mails = []

    def spy(kind):
        async def fake(*args, **kwargs):
            mails.append({"kind": kind, "args": args, "to": args[0], "brand": kwargs.get("brand")})
            return True

        monkeypatch.setattr(email_service, f"send_{kind}_email", fake)

    for kind in ("verification", "password_reset", "welcome", "club_invitation", "consent_request"):
        spy(kind)
    return mails


def _one(sent: list, kind: str, to: str) -> dict:
    found = [mail for mail in sent if mail["kind"] == kind and mail["to"] == to]
    assert len(found) == 1, (kind, to, sent)
    return found[0]


def _host(factory, label: str) -> str:
    return f"{factory.prefix}-{label}.example".lower()


def _site_headers(host: str) -> dict:
    return {"X-Site-Host": host, PROXY_AUTH_HEADER: SECRET}


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def _brand(client, world, club: dict, **body) -> None:
    response = await client.patch(f"{CLUBS}/{club['id']}/brand",
                                  headers=world["master"]["headers"], json=body)
    assert response.status_code == 200, response.text


async def _site(client, world, club: dict, host: str) -> dict:
    headers = world["master"]["headers"]
    response = await client.post(f"{CLUBS}/{club['id']}/sites", headers=headers, json={"host": host})
    assert response.status_code == 201, response.text
    return await _set_status(client, world, response.json(), "active")


async def _set_status(client, world, site: dict, value: str) -> dict:
    response = await client.patch(f"/api/v1/club-sites/{site['id']}",
                                  headers=world["master"]["headers"], json={"status": value})
    assert response.status_code == 200, response.text
    return response.json()


@pytest_asyncio.fixture(scope="module")
async def world(client, factory):
    association = await factory.org("assoc", "association")
    master = await factory.user("master", "MASTER_GC")
    club = await factory.org("club", "club", association)
    host = _host(factory, "mahanaim")
    world = {"association": association, "master": master, "club": club, "host": host}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(settings, "PROXY_SHARED_SECRET", SECRET)
        await _brand(client, world, club, display_name=NAME, color="#1D4ED8", published=True)
        await _site(client, world, club, host)
    return world


async def _register(client, factory, label: str, headers: dict | None = None, **extra) -> dict:
    body = {"email": factory.email(label), "password": DEFAULT_PASSWORD,
            "name": factory.name(label), **extra}
    response = await client.post(f"{AUTH}/register", json=body, headers=headers or {})
    assert response.status_code == 201, response.text
    return response.json()


async def _forgot(client, factory, label: str, headers: dict | None = None, **extra) -> None:
    response = await client.post(f"{AUTH}/forgot-password",
                                 json={"email": factory.email(label), **extra},
                                 headers=headers or {})
    assert response.status_code == 200, response.text


def _is_the_club(brand, host: str) -> None:
    assert brand is not None
    assert (brand.name, brand.origin, brand.color) == (NAME, f"https://{host}", "#1D4ED8")


# ----------------------------------------------------------------------------
# The request's site: verification, password reset, welcome
# ----------------------------------------------------------------------------
@requires_db
async def test_register_from_the_club_site(client, factory, world, sent):
    host = world["host"]
    await _register(client, factory, "reg", _site_headers(host))
    _is_the_club(_one(sent, "verification", factory.email("reg"))["brand"], host)


@requires_db
async def test_forgot_password_from_the_club_site(client, factory, world, sent):
    host = world["host"]
    await _register(client, factory, "forgot")
    await _forgot(client, factory, "forgot", _site_headers(host), host="events")
    mail = _one(sent, "password_reset", factory.email("forgot"))
    # The club's site beats `host`: the brand is what the sender builds the link from.
    _is_the_club(mail["brand"], host)


@requires_db
@pytest.mark.parametrize("way", ["code", "link"])
async def test_resend_and_welcome(client, factory, world, sent, way):
    host, label = world["host"], f"welcome-{way}"
    created = await _register(client, factory, label)
    session = _bearer(created["access_token"])
    sent.clear()

    resent = await client.post(f"{AUTH}/send-verification-email",
                               headers={**session, **_site_headers(host)})
    assert resent.status_code == 200, resent.text
    mail = _one(sent, "verification", factory.email(label))
    _is_the_club(mail["brand"], host)

    _, _, code, token = mail["args"][:4]
    if way == "code":
        verified = await client.post(f"{AUTH}/verify-email", json={"code": code},
                                     headers={**session, **_site_headers(host)})
    else:
        verified = await client.post(f"{AUTH}/verify-email-link", json={"token": token},
                                     headers=_site_headers(host))
    assert verified.status_code == 200, verified.text
    _is_the_club(_one(sent, "welcome", factory.email(label))["brand"], host)


@requires_db
@pytest.mark.parametrize("case", ["no_headers", "no_secret", "wrong_secret", "unknown_host",
                                  "garbage_host"])
async def test_untrusted_or_unknown_site_is_ignored(client, factory, world, sent, case):
    host = world["host"]
    headers = {
        "no_headers": {},
        "no_secret": {"X-Site-Host": host},
        "wrong_secret": {"X-Site-Host": host, PROXY_AUTH_HEADER: "wrong" * 8},
        "unknown_host": _site_headers("no-such-club.example"),
        "garbage_host": _site_headers("%%%"),
    }[case]
    label = f"no-{case}".replace("_", "-")

    created = await _register(client, factory, label, headers)
    session = _bearer(created["access_token"])
    await _forgot(client, factory, label, headers)
    resent = await client.post(f"{AUTH}/send-verification-email", headers={**session, **headers})
    assert resent.status_code == 200, resent.text
    token = [mail for mail in sent if mail["kind"] == "verification"][-1]["args"][3]
    verified = await client.post(f"{AUTH}/verify-email-link", json={"token": token},
                                 headers=headers)
    assert verified.status_code == 200, verified.text

    assert sorted(mail["kind"] for mail in sent) == [
        "password_reset", "verification", "verification", "welcome"]
    assert [mail["brand"] for mail in sent] == [None] * 4


@requires_db
async def test_a_failing_brand_lookup_does_not_break_the_request(client, factory, world, sent,
                                                                 monkeypatch):
    """A database error in the lookup aborts its transaction: the request's own must survive."""

    async def broken(db, host):
        await db.execute(text("SELECT 1 / 0"))

    monkeypatch.setattr(site_context, "resolve_host", broken)
    headers = _site_headers(world["host"])

    created = await _register(client, factory, "broken", headers)
    session = _bearer(created["access_token"])
    await _forgot(client, factory, "broken", headers)
    resent = await client.post(f"{AUTH}/send-verification-email",
                               headers={**session, **headers})
    assert resent.status_code == 200, resent.text
    code = [mail for mail in sent if mail["kind"] == "verification"][-1]["args"][2]
    verified = await client.post(f"{AUTH}/verify-email", json={"code": code},
                                 headers={**session, **headers})
    assert verified.status_code == 200, verified.text

    assert sorted(mail["kind"] for mail in sent) == [
        "password_reset", "verification", "verification", "welcome"]
    assert [mail["brand"] for mail in sent] == [None] * 4
    row = await fetch_one("SELECT verification_status FROM users WHERE email = :email",
                          email=factory.email("broken"))
    assert row["verification_status"] == "VERIFIED"


# ----------------------------------------------------------------------------
# The club's site: invitation and guardian consent
# ----------------------------------------------------------------------------
async def _invite(client, world, club: dict, **body) -> dict:
    response = await client.post(f"{CLUBS}/{club['id']}/invitations",
                                 headers=world["master"]["headers"],
                                 json={"role": "STUDENT", **body})
    assert response.status_code == 201, response.text
    return response.json()


def _check_links(created: dict, origin: str, *, branded: bool) -> None:
    assert created["url"] == f"{origin}/join?t={created['token']}"
    whatsapp = unquote(created["whatsapp_url"])
    assert whatsapp.startswith("https://wa.me/?text=")
    assert whatsapp.endswith(created["url"])
    assert ("Adventist.Club" in whatsapp) is not branded


async def _minor_joins(client, factory, label: str, token: str) -> str:
    guardian = factory.email(f"{label}-guardian")
    await _register(client, factory, label, birth_date=MINOR_BIRTH_DATE,
                    invitation_token=token, guardian_email=guardian)
    return guardian


@requires_db
async def test_invitation_and_consent_use_the_club_site(client, factory, world, sent):
    """Created from the shared panel, with no site headers at all."""
    club, host = world["club"], world["host"]
    guest = factory.email("guest")
    created = await _invite(client, world, club, email=guest)
    _check_links(created, f"https://{host}", branded=True)
    mail = _one(sent, "club_invitation", guest)
    _is_the_club(mail["brand"], host)
    assert mail["args"][3] == created["url"]

    link = await _invite(client, world, club, max_uses=5)
    renewed = await client.post(
        f"{CLUBS}/{club['id']}/invitations/{link['invitation']['id']}/renew",
        headers=world["master"]["headers"])
    assert renewed.status_code == 201, renewed.text
    _check_links(renewed.json(), f"https://{host}", branded=True)

    guardian = await _minor_joins(client, factory, "minor", renewed.json()["token"])
    consent = _one(sent, "consent_request", guardian)
    _is_the_club(consent["brand"], host)
    assert consent["args"][3].startswith(f"https://{host}/consent?t=")


async def _assert_platform(client, factory, world, sent, club: dict, label: str,
                           host: str | None) -> None:
    """Sign-up, invitation and consent of `club` look as they always did."""
    headers = _site_headers(host) if host else {}
    await _register(client, factory, f"{label}-reg", headers)
    assert _one(sent, "verification", factory.email(f"{label}-reg"))["brand"] is None

    guest = factory.email(f"{label}-guest")
    created = await _invite(client, world, club, email=guest)
    _check_links(created, settings.frontend_url, branded=False)
    mail = _one(sent, "club_invitation", guest)
    assert (mail["brand"], mail["args"][3]) == (None, created["url"])

    link = await _invite(client, world, club, max_uses=5)
    guardian = await _minor_joins(client, factory, f"{label}-minor", link["token"])
    consent = _one(sent, "consent_request", guardian)
    assert consent["brand"] is None
    assert consent["args"][3].startswith(f"{settings.frontend_url}/consent?t=")


@requires_db
async def test_out_of_step_brand_falls_back(client, factory, world, sent):
    club = await factory.org("off", "club", world["association"])
    await _assert_platform(client, factory, world, sent, club, "nosite", None)

    host = _host(factory, "off")
    await _brand(client, world, club, color="#1D4ED8", published=True)
    site = await _site(client, world, club, host)
    await _set_status(client, world, site, "disabled")
    await _assert_platform(client, factory, world, sent, club, "disabled", host)

    await _set_status(client, world, site, "active")
    await _brand(client, world, club, published=False)
    await _assert_platform(client, factory, world, sent, club, "unpublished", host)


# ----------------------------------------------------------------------------
# What the senders do with a brand
# ----------------------------------------------------------------------------
async def test_send_wrappers_use_brand(monkeypatch):
    calls = []

    async def fake_send(to, subject, html, *, from_name=None):
        calls.append((subject, from_name, html))
        return True

    monkeypatch.setattr(email_service, "send_email", fake_send)
    origin = BRAND.origin
    link = f"{origin}/join?t=tok-4"

    await email_service.send_verification_email("a@b.c", "Ana", "123456", "tok-1", "events", BRAND)
    await email_service.send_password_reset_email(
        "a@b.c", "Ana", "123456", "tok-2", "events", brand=BRAND)
    await email_service.send_welcome_email("a@b.c", "Ana", "STUDENT", brand=BRAND)
    await email_service.send_club_invitation_email(
        "a@b.c", "Orión", "STUDENT", link, "Luis", brand=BRAND)
    await email_service.send_consent_request_email(
        "a@b.c", "Ana", "Orión", f"{origin}/consent?t=tok-5", brand=BRAND)

    assert [(subject, from_name) for subject, from_name, _ in calls] == [
        (f"Verifica tu cuenta - {NAME}", NAME),
        (f"Restablecer Contraseña - {NAME}", NAME),
        (f"¡Bienvenido a {NAME}! 🎉", NAME),
        (f"Te invitaron a Orión - {NAME}", NAME),
        (f"Autorización para unirse a un club - {NAME}", NAME),
    ]
    links = [f"{origin}/verify-email?token=tok-1", f"{origin}/reset-password?token=tok-2",
             f"{origin}/auth/login", link, f"{origin}/consent?t=tok-5"]
    for (subject, _, html), expected in zip(calls, links):
        assert f'href="{expected}"' in html, subject
        assert "Adventist.Club" not in html, subject


@pytest.mark.parametrize("origin", [
    "", "clubmahanaim.org", "http://clubmahanaim.org", "https://clubmahanaim.org/",
    "https://clubmahanaim.org/x", "https://clubmahanaim.org:443", "https://Club.org",
    "https://club.org\n", "https://-club.org", "https://club.org.", "javascript:alert(1)",
])
def test_email_brand_refuses_anything_but_an_https_origin(origin):
    with pytest.raises(ValueError):
        email_service.EmailBrand(name=NAME, origin=origin)


@pytest.mark.parametrize("canonical_host", ["", "club.org/x", "club.org:8080", "Club.org"])
def test_a_site_without_a_usable_host_sends_the_platform_mail(canonical_host):
    resolved = site_context.ResolvedSite(
        SimpleNamespace(id=uuid.uuid4(), name="Club", logo_url=None),
        SimpleNamespace(display_name=NAME, color="#1D4ED8"), None, canonical_host)
    assert site_context.email_brand(resolved) is None


def test_email_brand_of_a_site():
    logo = "https://media.example/logo.webp"
    resolved = site_context.ResolvedSite(
        SimpleNamespace(id=uuid.uuid4(), name="Club Mahanaim", logo_url=logo),
        SimpleNamespace(display_name=None, color="#1D4ED8"), None, "clubmahanaim.org")
    assert site_context.email_brand(resolved) == email_service.EmailBrand(
        name="Club Mahanaim", origin="https://clubmahanaim.org", logo_url=logo, color="#1D4ED8")
    assert site_context.email_brand(None) is None


# ----------------------------------------------------------------------------
# return_to of the organization invitations
# ----------------------------------------------------------------------------
@requires_db
async def test_return_to_accepts_an_active_club_site(client, factory, world):
    club = await factory.org("back", "club", world["association"])
    host = _host(factory, "back")
    url = f"https://{host}/dash"

    async def check():
        async with SessionLocal() as db:
            return await org_invitations.clean_return_to(db, url)

    with pytest.raises(HTTPException) as refused:
        await check()
    assert refused.value.status_code == 422

    site = await _site(client, world, club, host)
    assert await check() == url

    await _set_status(client, world, site, "disabled")
    with pytest.raises(HTTPException):
        await check()
