"""The access e-mails of a club's own site: its name, its logo and links back to its domain.

Four of them: verification, password reset, welcome and club invitation. The first three follow
the site the request came from (`X-Site-Host`, believed only from the web app's server), the reset
only for the club's own accounts; the invitation follows the club's primary domain. The guardian
consent is always the platform's.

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
from app.models import Organization, User
from app.rate_limit import PROXY_AUTH_HEADER
from app.routers.auth import FORGOT_PASSWORD_MESSAGE
from app.services import org_invitations, site_context
from app.services import email as email_service
from tests.conftest import DEFAULT_PASSWORD, fetch_one, module_factory, requires_db

factory = module_factory("siteemail")

AUTH = "/api/v1/auth"
CLUBS = "/api/v1/clubs"
SECRET = "s" * 40
NAME = "Mahanaim"
MINOR_BIRTH_DATE = "2014-05-04"
BRAND = email_service.EmailBrand(name=NAME, origin="https://clubmahanaim.org")
SEND_PASSWORD_RESET = email_service.send_password_reset_email  # the real one, under `sent`


@pytest.fixture(autouse=True)
def _site_settings(monkeypatch):
    monkeypatch.setattr(settings, "PROXY_SHARED_SECRET", SECRET)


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


async def _exec(sql: str, **params) -> None:
    async with SessionLocal() as db:
        await db.execute(text(sql), params)
        await db.commit()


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
async def test_a_mail_from_a_space_leads_to_the_door(client, factory, world, sent):
    club = await factory.org("spaced", "club", world["association"])
    door = _host(factory, "spaced")
    await _brand(client, world, club, display_name=NAME, color="#1D4ED8", published=True)
    await _site(client, world, club, door)
    response = await client.post(f"{CLUBS}/{club['id']}/sites",
                                 headers=world["master"]["headers"],
                                 json={"host": f"admin.{door}", "surface": "admin"})
    assert response.status_code == 201, response.text
    await _set_status(client, world, response.json(), "active")

    await _register(client, factory, "from-space", _site_headers(f"admin.{door}"))

    _is_the_club(_one(sent, "verification", factory.email("from-space"))["brand"], door)


async def _account(factory, label: str, club: dict | None = None, *, role: str = "STUDENT",
                   organization: dict | None = None, status: str = "ACTIVE") -> dict:
    """An account and, with `club`, its membership there."""
    user = await factory.user(label, role, (organization or club or {}).get("id"))
    if club is not None:
        await _exec(
            "INSERT INTO club_memberships (id, user_id, club_id, role, status, source, started_at)"
            " VALUES (gen_random_uuid(), :u, :c, 'STUDENT', :s, 'ADMIN', now())",
            u=uuid.UUID(user["id"]), c=uuid.UUID(club["id"]), s=status)
    return user


@requires_db
@pytest.mark.parametrize("case, club_link", [
    ("member", True),
    ("club-director", True),
    ("no-membership", False),
    ("other-club", False),
    ("pending", False),
    ("removed", False),
    ("coordinator", False),
    ("second-role", False),
    ("retired-second-role", True),
    ("master", False),
])
async def test_forgot_password_link_goes_to_the_club_only_for_its_own_people(
        client, factory, world, sent, monkeypatch, case, club_link):
    """Whoever controls the club's domain can read the token, so only accounts that belong to
    the club, and hold nothing above it, are sent there. The answer never tells which."""
    club, association = world["club"], world["association"]
    label = f"fp-{case}"
    if case == "no-membership":
        # Attached to the club by its account, but not a member of it.
        await _account(factory, label, organization=club)
    elif case == "other-club":
        await _account(factory, label, await factory.org("fp-other", "club", association))
    elif case in ("pending", "removed"):
        status = {"pending": "PENDING_APPROVAL", "removed": "ENDED"}[case]
        await _account(factory, label, club, status=status)
    elif case == "coordinator":
        zone = await factory.org("fp-zone", "zone", association)
        await _account(factory, label, club, role="COORDINATOR_ZONE", organization=zone)
    elif case == "master":
        await _account(factory, label, club, role="MASTER_GC")
    elif case == "club-director":
        await _account(factory, label, club, role="CLUB_DIRECTOR")
    else:
        user = await _account(factory, label, club)
        if case != "member":
            await _exec(
                "INSERT INTO role_assignments (user_id, role, organization_id, is_primary, source,"
                " status, ended_at) VALUES (:u, 'ADMIN_ASSOCIATION', :o, false, 'ADMIN', "
                + ("'ACTIVE', NULL)" if case == "second-role" else "'ENDED', now())"),
                u=uuid.UUID(user["id"]), o=uuid.UUID(association["id"]))

    delivered = []

    async def fake_send(to, subject, html, *, from_name=None):
        delivered.append((to, subject, html, from_name))
        return True

    monkeypatch.setattr(email_service, "send_password_reset_email", SEND_PASSWORD_RESET)
    monkeypatch.setattr(email_service, "send_email", fake_send)
    response = await client.post(f"{AUTH}/forgot-password", json={"email": factory.email(label)},
                                 headers=_site_headers(world["host"]))
    assert (response.status_code, response.json()) == (200, {"message": FORGOT_PASSWORD_MESSAGE})

    [(to, subject, html, from_name)] = delivered
    assert to == factory.email(label)
    club_origin = f"https://{world['host']}"
    if club_link:
        assert f'href="{club_origin}/reset-password?token=' in html
        assert (subject, from_name) == (f"Restablecer Contraseña - {NAME}", NAME)
    else:
        assert f'href="{settings.frontend_url}/reset-password?token=' in html
        assert world["host"] not in html and NAME not in html
        assert (subject, from_name) == ("Restablecer Contraseña - Adventist.Club", None)


@requires_db
async def test_forgot_password_of_an_unknown_address(client, factory, world, sent):
    response = await client.post(f"{AUTH}/forgot-password",
                                 json={"email": factory.email("fp-nobody")},
                                 headers=_site_headers(world["host"]))
    assert (response.status_code, response.json()) == (200, {"message": FORGOT_PASSWORD_MESSAGE})
    assert sent == []


@requires_db
async def test_forgot_password_keeps_the_named_host(client, factory, world, sent):
    """The club's site beats `host` for its members; for anyone else `host` works as always."""
    await _account(factory, "fp-host-in", world["club"])
    await _account(factory, "fp-host-out")
    for label in ("fp-host-in", "fp-host-out"):
        await _forgot(client, factory, label, _site_headers(world["host"]), host="events")
    _is_the_club(_one(sent, "password_reset", factory.email("fp-host-in"))["brand"], world["host"])
    outsider = _one(sent, "password_reset", factory.email("fp-host-out"))
    assert (outsider["brand"], outsider["args"][4]) == (None, "events")


@requires_db
async def test_forgot_password_falls_back_when_the_roles_cannot_be_read(client, factory, world,
                                                                        sent, monkeypatch):
    await _account(factory, "fp-broken", world["club"])

    async def broken(db, user):
        await db.execute(text("SELECT 1 / 0"))

    monkeypatch.setattr(site_context, "effective_roles", broken)
    await _forgot(client, factory, "fp-broken", _site_headers(world["host"]))
    assert _one(sent, "password_reset", factory.email("fp-broken"))["brand"] is None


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
# The club's site: invitation, and the guardian consent that ignores it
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


async def _minor_joins(client, factory, label: str, token: str,
                       headers: dict | None = None) -> str:
    guardian = factory.email(f"{label}-guardian")
    await _register(client, factory, label, headers, birth_date=MINOR_BIRTH_DATE,
                    invitation_token=token, guardian_email=guardian)
    return guardian


@requires_db
async def test_invitation_uses_the_club_site_and_consent_never_does(client, factory, world, sent):
    """Created from the shared panel, with no site headers at all. The consent makes whoever
    holds its token a guardian of a minor: it stays on the platform, whatever the club has."""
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

    guardian = await _minor_joins(client, factory, "minor", renewed.json()["token"],
                                  _site_headers(host))
    consent = _one(sent, "consent_request", guardian)
    assert consent["brand"] is None
    assert consent["args"][3].startswith(f"{settings.frontend_url}/consent?t=")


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

    assert [(subject, from_name) for subject, from_name, _ in calls] == [
        (f"Verifica tu cuenta - {NAME}", NAME),
        (f"Restablecer Contraseña - {NAME}", NAME),
        (f"¡Bienvenido a {NAME}! 🎉", NAME),
        (f"Te invitaron a Orión - {NAME}", NAME),
    ]
    links = [f"{origin}/verify-email?token=tok-1", f"{origin}/reset-password?token=tok-2",
             f"{origin}/auth/login", link]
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
async def _org_invite(client, world, organization: dict, role: str, email: str, return_to: str):
    return await client.post(f"/api/v1/org-nodes/{organization['id']}/invitations",
                             headers=world["master"]["headers"],
                             json={"role": role, "email": email, "return_to": return_to})


def _refused(response) -> None:
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == org_invitations.RETURN_TO_INVALID


@requires_db
async def test_return_to_a_club_site_only_for_that_club(client, factory, world):
    club = await factory.org("back", "club", world["association"])
    other = await factory.org("back-other", "club", world["association"])
    host = _host(factory, "back")
    url = f"https://{host}/dash"

    _refused(await _org_invite(client, world, club, "CLUB_DIRECTOR", factory.email("rt-1"), url))
    site = await _site(client, world, club, host)
    created = await _org_invite(client, world, club, "CLUB_DIRECTOR", factory.email("rt-1"), url)
    assert created.status_code == 201, created.text
    created = created.json()
    assert created["invitation"]["return_to"] == url
    assert created["url"] == f"https://{host}/invitacion?t={created['token']}"

    # The token of any other invitation never travels to this club's domain.
    for organization, role in ((world["association"], "ADMIN_ASSOCIATION"),
                               (world["association"], "INSTRUCTOR"), (other, "CLUB_DIRECTOR")):
        _refused(await _org_invite(client, world, organization, role, factory.email("rt-2"), url))
    async with SessionLocal() as db:
        with pytest.raises(HTTPException) as refused:
            await org_invitations.create(
                db, organization=await db.get(Organization, uuid.UUID(world["association"]["id"])),
                actor=await db.get(User, uuid.UUID(world["master"]["id"])),
                role=org_invitations.EVENT_STAFF, email=factory.email("rt-3"), return_to=url,
                on_accept={"event_id": str(uuid.uuid4())}, event_authorized=True)
    assert (refused.value.status_code, refused.value.detail) == (
        422, org_invitations.RETURN_TO_INVALID)

    for bad in (f"http://{host}/dash", f"https://{host}:443/dash", f"https://{host}:8443/dash",
                f"https://{host}:/dash", f"https://a.{host}/dash"):
        _refused(await _org_invite(client, world, club, "CLUB_DIRECTOR", factory.email("rt-4"), bad))

    # With the domain disabled: refused in a new one, dropped when an older one is sent again.
    await _set_status(client, world, site, "disabled")
    _refused(await _org_invite(client, world, club, "CLUB_DIRECTOR", factory.email("rt-5"), url))
    resent = await client.post(
        f"/api/v1/org-nodes/{club['id']}/invitations/{created['invitation']['id']}/resend",
        headers=world["master"]["headers"])
    assert resent.status_code == 201, resent.text
    resent = resent.json()
    assert resent["invitation"]["return_to"] is None
    assert resent["url"] == f"{settings.frontend_url}/invitacion?t={resent['token']}"


@requires_db
async def test_resend_keeps_a_club_site_that_is_still_good(client, factory, world):
    url = f"https://{world['host']}/dash"
    created = await _org_invite(client, world, world["club"], "CLUB_DIRECTOR",
                                factory.email("rt-keep"), url)
    assert created.status_code == 201, created.text
    resent = await client.post(
        f"/api/v1/org-nodes/{world['club']['id']}/invitations"
        f"/{created.json()['invitation']['id']}/resend", headers=world["master"]["headers"])
    assert resent.status_code == 201, resent.text
    assert resent.json()["invitation"]["return_to"] == url
