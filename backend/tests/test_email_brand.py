"""The four e-mails a club's site sends carry the club's brand, and nothing of the platform's;
the guardian consent never takes one.

No database. Without a brand they must be the very bytes they were before brands existed.
"""
import hashlib
import inspect
import re
from email.utils import parseaddr

import pytest

from app.config import settings
from app.services import email as mail

LINK = "https://app.example.test/path?t=abc&x=1"
HOSTILE = '<script>"x"</script>'
ORIGIN = "https://clubmahanaim.org"
BRAND = mail.EmailBrand(
    name="Club Mahanaim",
    origin=ORIGIN,
    logo_url="https://media.test/clubs/x/logo-abc.webp",
    color="#1D4ED8",
)

# (id, factory(**kwargs): passes `brand` through only when it is given)
FACTORIES = [
    ("verification", lambda **kw: mail.verification_email_html("Ana", "482913", LINK, **kw)),
    ("password_reset", lambda **kw: mail.password_reset_email_html("Ana", "730511", LINK, **kw)),
    ("welcome_member", lambda **kw: mail.welcome_email_html("Ana", "STUDENT", **kw)),
    ("welcome_staff", lambda **kw: mail.welcome_email_html("Dan", "ADMIN_ASSOCIATION", **kw)),
    ("club_invitation", lambda **kw: mail.club_invitation_email_html("Orión", "STUDENT", LINK, "Luis", **kw)),
]
IDS = [case[0] for case in FACTORIES]
PLATFORM_NAMES = re.compile(r"adventist\.club|conquistadores\.app", re.I)

# sha256 of the UTF-8 bytes of each FACTORIES mail and of the consent one, produced by running the code of commit
# 8944dad (before this module existed) with the arguments above and the three settings of
# `_pinned_settings`. They are not to be regenerated from the code under test.
GOLDEN = {
    "verification": "b0b17d16b0e86dd6d040587ad82a9edb6c35b8549521a52db8704bb3654528ba",
    "password_reset": "9fe794e95eba6ac38adea878c045a265f1e0c6e8222ae3d22f7a58e32a21d00c",
    "welcome_member": "6e3d66e870f1fea1ae48f97547f1d58a35e31ec5580a28af301f4da6837f3eab",
    "welcome_staff": "75ae17500c667384396a57991c8ae58e73cc7a77e2d7916ba81465f0b785fcab",
    "club_invitation": "f8bd15c6262c92a51e9184b005c76ffe3ecab06389fc5119af96999ef74e489a",
    "consent_request": "346aa2e08de8c7acda71297416a89e48d02ed74bf222878b0d35ae46a8590d70",
}


@pytest.fixture(autouse=True)
def _pinned_settings(monkeypatch):
    monkeypatch.setattr(settings, "R2_PUBLIC_URL", "https://media.example.test")
    monkeypatch.setattr(settings, "FRONTEND_URL", "https://app.example.test")
    monkeypatch.setattr(settings, "ADMIN_WEB_URL", "https://admin.example.test")


def _without_style(html: str) -> str:
    return re.sub(r"<style>.*?</style>", "", html, flags=re.S)


@pytest.mark.parametrize("case_id,factory", FACTORIES, ids=IDS)
def test_branded_mail_never_names_the_platform(case_id, factory, monkeypatch):
    # The real addresses, so that a leftover link to the product would be caught.
    monkeypatch.setattr(settings, "FRONTEND_URL", "https://conquistadores.app")
    monkeypatch.setattr(settings, "ADMIN_WEB_URL", "https://admin.adventist.club")
    html = factory(brand=BRAND)
    visible = re.sub(r'src="[^"]*"', "", html)

    assert PLATFORM_NAMES.findall(visible) == []
    assert "Club Mahanaim" in html and BRAND.logo_url in html and ORIGIN in html
    assert f'alt="{BRAND.name}"' in html and html.count("<img") == 1
    assert f">{BRAND.name}</p>" in html  # footer tagline
    assert f'href="{ORIGIN}"' in html and ">clubmahanaim.org</a>" in html
    assert 'bgcolor="#1D4ED8"' in html
    assert not any(stripe in html for stripe in mail.BRAND_STRIPES)
    assert "None" not in html and "{" not in _without_style(html)


@pytest.mark.parametrize("case_id,factory", FACTORIES, ids=IDS)
def test_without_brand_nothing_changes(case_id, factory):
    assert factory(brand=None) == factory()
    assert hashlib.sha256(factory().encode()).hexdigest() == GOLDEN[case_id]


def test_branded_verification_opening():
    brand = mail.EmailBrand(name="Orión & Co", origin=ORIGIN)
    html = mail.verification_email_html("Ana", "482913", LINK, brand=brand)
    assert "Gracias por crear tu cuenta en Orión &amp; Co. Para activar tu cuenta" in html
    assert "ecosistema digital" not in html.lower()
    assert "ecosistema digital" in mail.verification_email_html("Ana", "482913", LINK)


def test_the_consent_mail_is_the_platform_s():
    html = mail.consent_request_email_html("Sofía", "Orión", LINK)
    assert hashlib.sha256(html.encode()).hexdigest() == GOLDEN["consent_request"]
    for function in (mail.consent_request_email_html, mail.send_consent_request_email):
        assert "brand" not in inspect.signature(function).parameters


@pytest.mark.parametrize("color", [None, "red", "#1D4ED8;x:url(//evil)", '#1D4ED8"', "#1D4ED8\n", "#FFF"])
@pytest.mark.parametrize("logo_url", [None, "javascript:alert(1)"])
def test_brand_without_logo_or_colour(color, logo_url):
    brand = mail.EmailBrand(name="club Mahanaim", origin=ORIGIN, logo_url=logo_url, color=color)
    html = mail.verification_email_html("Ana", "482913", LINK, brand=brand)

    assert "<img" not in html and "javascript:" not in html
    assert f'bgcolor="{mail.CARD}" style="width:48px' in html
    assert ">C</td>" in html
    assert 'height="4"' not in html  # no stripe at all
    if color:
        assert color not in html


def test_initial_stays_readable_on_a_light_colour():
    def initial_ink(color):
        brand = mail.EmailBrand(name="Club", origin=ORIGIN, color=color)
        html = mail.verification_email_html("Ana", "482913", LINK, brand=brand)
        return re.search(r"font-weight:800;color:(#[0-9a-f]{6});[^>]*>C</td>", html).group(1)

    assert initial_ink("#FFD700") == mail.BUTTON_TEXT
    assert initial_ink("#1D4ED8") == mail.TEXT


@pytest.mark.parametrize("case_id,factory", FACTORIES, ids=IDS)
def test_hostile_brand_name_is_escaped(case_id, factory):
    for logo_url in (BRAND.logo_url, None):
        brand = mail.EmailBrand(name=HOSTILE, origin=ORIGIN, logo_url=logo_url, color="#1D4ED8")
        html = factory(brand=brand)
        assert "<script>" not in html
        assert "&lt;script&gt;&quot;x&quot;&lt;/script&gt;" in html


def test_hostile_brand_addresses_stay_inside_their_attribute():
    brand = mail.EmailBrand(name="Club", origin=ORIGIN, logo_url='https://media.test/a.png"><script>')
    # The constructor refuses such an origin: forced past it to check the templates escape it too.
    object.__setattr__(brand, "origin", 'https://club.test/"><script>')
    html = mail.welcome_email_html("Ana", "STUDENT", brand=brand)
    assert "<script>" not in html


def test_a_bad_link_falls_back_to_the_club_site():
    html = mail.club_invitation_email_html("Orión", "STUDENT", "javascript:alert(1)", "Ana", brand=BRAND)
    assert "javascript:" not in html and "app.example.test" not in html
    assert f'href="{ORIGIN}"' in html


@pytest.mark.parametrize("role", [*mail.ROLE_NAMES, "SOMETHING_NEW"])
def test_welcome_of_every_role_stays_on_the_club_site(role, monkeypatch):
    monkeypatch.setattr(settings, "FRONTEND_URL", "https://conquistadores.app")
    monkeypatch.setattr(settings, "ADMIN_WEB_URL", "https://admin.adventist.club")
    html = mail.welcome_email_html("Dan", role, brand=BRAND)
    assert PLATFORM_NAMES.findall(re.sub(r'src="[^"]*"', "", html)) == []
    assert f'href="{ORIGIN}/auth/login"' in html
    assert "/admin" not in html and "Ir a la administración" not in html
    assert "Entra en clubmahanaim.org para empezar." in html


def test_subject_for():
    assert mail.subject_for("Verifica tu cuenta - Adventist.Club", BRAND) == "Verifica tu cuenta - Club Mahanaim"
    assert mail.subject_for("¡Bienvenido a Adventist.Club! 🎉", BRAND) == "¡Bienvenido a Club Mahanaim! 🎉"
    assert mail.subject_for("Verifica tu cuenta - Adventist.Club", None) == "Verifica tu cuenta - Adventist.Club"
    # Only the last one: a club may be called like the platform.
    assert (
        mail.subject_for("Te invitaron a Adventist.Club Norte - Adventist.Club", BRAND)
        == "Te invitaron a Adventist.Club Norte - Club Mahanaim"
    )
    dirty = mail.EmailBrand(name="Club\r\nBcc: x@y.z", origin=ORIGIN)
    subject = mail.subject_for("Verifica tu cuenta - Adventist.Club", dirty)
    assert "\r" not in subject and "\n" not in subject


def test_from_header(monkeypatch):
    monkeypatch.setattr(settings, "EMAIL_FROM", "Adventist.Club <hi@adventist.club>")
    assert mail._from_header("Club Mahanaim") == "Club Mahanaim <hi@adventist.club>"
    assert mail._from_header(None) == "Adventist.Club <hi@adventist.club>"
    assert mail._from_header() == "Adventist.Club <hi@adventist.club>"
    assert mail._from_header("\r\n\t ") == "Adventist.Club <hi@adventist.club>"

    for name in ('Mal"o\r\nBcc: x@y.z', "Otro <otro@evil.test>", "Orión\u2028Bcc: x@y.z",
                 'Orión\\" <otro@evil.test>, "x'):
        header = mail._from_header(name)
        assert not any(c in header for c in "\r\n\u2028\\")
        assert header.endswith(" <hi@adventist.club>")
        assert header.count("<") == header.count(">") == 1 and header.count('"') in (0, 2)
        assert parseaddr(header)[1] == "hi@adventist.club"

    assert mail._from_header("x" * 200) == "x" * 80 + " <hi@adventist.club>"


FAMILY = "\U0001f468\u200d\U0001f469\u200d\U0001f467"


@pytest.mark.parametrize("name, header", [
    # UTF-8 between quotes, never an RFC 2047 encoded word: Resend takes JSON, not a MIME header.
    ("Orión", '"Orión" <hi@adventist.club>'),
    ("Club \u26fa Orión", '"Club \u26fa Orión" <hi@adventist.club>'),
    (f"Familia {FAMILY}", f'"Familia {FAMILY}" <hi@adventist.club>'),
    (" Orión\t \r\n del  Sur ", '"Orión del Sur" <hi@adventist.club>'),
    ("Or\u202eió\x00n", '"Orión" <hi@adventist.club>'),
    ("ñ" * 180, '"' + "ñ" * 80 + '" <hi@adventist.club>'),
    ("Club  del\tSur", "Club del Sur <hi@adventist.club>"),
    ('<>"\\\r\n', "Adventist.Club <hi@adventist.club>"),
    ("\u200d", "Adventist.Club <hi@adventist.club>"),
    ("", "Adventist.Club <hi@adventist.club>"),
])
def test_from_header_of_any_club_name(monkeypatch, name, header):
    monkeypatch.setattr(settings, "EMAIL_FROM", "Adventist.Club <hi@adventist.club>")
    assert mail._from_header(name) == header


def test_from_header_leaves_no_loose_joiner_at_the_cut(monkeypatch):
    monkeypatch.setattr(settings, "EMAIL_FROM", "hi@adventist.club")
    header = mail._from_header("x" * 78 + FAMILY)
    assert header == '"' + "x" * 78 + '\U0001f468" <hi@adventist.club>'


def test_one_line():
    assert mail._one_line(f"Club\r\nSur\t{FAMILY}\u2028\x07fin") == f"Club Sur {FAMILY} fin"


def test_from_header_with_a_bare_sender(monkeypatch):
    monkeypatch.setattr(settings, "EMAIL_FROM", "hi@adventist.club")
    monkeypatch.setattr(settings, "EMAIL_FROM_NAME", "Adventist.Club")
    assert mail._from_header("Club Mahanaim") == "Club Mahanaim <hi@adventist.club>"
    assert mail._from_header() == "Adventist.Club <hi@adventist.club>"


async def test_send_email_passes_the_from(monkeypatch):
    import resend

    sent = []
    monkeypatch.setattr(settings, "RESEND_API_KEY", "re_test_not_a_key")
    monkeypatch.setattr(settings, "EMAIL_FROM", "Adventist.Club <hi@adventist.club>")
    monkeypatch.setattr(resend.Emails, "send", sent.append)
    monkeypatch.setattr(resend, "api_key", None)

    assert await mail.send_email("a@example.test", "Hola", "<p>x</p>", from_name="Club Mahanaim")
    assert await mail.send_email("a@example.test", "Hola", "<p>x</p>")
    assert [message["from"] for message in sent] == [
        "Club Mahanaim <hi@adventist.club>",
        "Adventist.Club <hi@adventist.club>",
    ]
