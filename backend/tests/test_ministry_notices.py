"""Who is told what is waiting, and which director's name is given, by ministry (D11)."""
import uuid
from datetime import date

import pytest
import pytest_asyncio

from app.db import SessionLocal
from app.models import Organization
from app.reach import reach_of
from app.security import utcnow
from app.services import email as email_service
from app.services import memberships as membership_service
from tests.conftest import fetch_all, module_factory, requires_db
from tests.join_helpers import club_with, execute, mails, verified  # noqa: F401
from tests.reach_helpers import staff, world
from tests.test_course_enrollment import _authorize
from tests.test_portfolio import _enroll, _honor, _submit

pytestmark = requires_db
factory = module_factory("ministrynotices")

MEMBERSHIPS = "/api/v1/memberships"
ENROLLMENTS = "/api/v1/portfolio/enrollments"
MINOR_BIRTH_DATE = date(2014, 5, 4)
STAFF = ("director", "ja", "dir_a", "dir_p", "sec_a", "ins_a", "ins_p", "cou_a")


async def _world(factory, label: str, *, pathfinders_direction: bool = True) -> dict:
    """`world` plus `ja` (a second direction of the whole club, newer than `director`), `dir_p`
    (unless told otherwise) and `ins_p`, both of pathfinders."""
    w = await world(factory, label)
    w["ja"] = await staff(factory, f"{label}-ja", w["club"], "CLUB_DIRECTOR")
    if pathfinders_direction:
        w["dir_p"] = await staff(
            factory, f"{label}-dir_p", w["club"], "CLUB_DIRECTOR", "pathfinders"
        )
    w["ins_p"] = await staff(factory, f"{label}-ins_p", w["club"], "INSTRUCTOR", "pathfinders")
    return w


async def _ask(client, club: dict, person: dict, **payload) -> None:
    created = await client.post(
        f"{MEMBERSHIPS}/requests", json={"club_id": club["id"], **payload},
        headers=person["headers"],
    )
    assert created.status_code == 201, created.text


async def _minor_asks(client, factory, mails, label: str, club: dict, **payload):  # noqa: F811
    """-> (the guardian, the consent token that was e-mailed)."""
    minor = await verified(factory, f"{label}-minor", birth_date=MINOR_BIRTH_DATE)
    guardian = await verified(factory, f"{label}-guardian", "PARENT_GUARDIAN")
    await _ask(client, club, minor, guardian_email=guardian["email"], **payload)
    consent = [mail for mail in mails if mail["kind"] == "consent"][-1]
    assert consent["to"] == guardian["email"]
    return guardian, consent["link"].rsplit("=", 1)[1]


async def _told(w: dict, kind: str) -> dict[str, int]:
    """Which of the club's staff have an unread notice of `kind` about the club, and its count."""
    rows = await fetch_all(
        "SELECT user_id::text AS user_id, count, (data->>'pending')::int AS pending"
        " FROM notifications WHERE kind = :k AND entity_id = :c AND read_at IS NULL",
        k=kind, c=w["club"]["id"],
    )
    # One notice per person, and the two places that carry the number agree.
    assert len({row["user_id"] for row in rows}) == len(rows)
    assert all(row["count"] == row["pending"] for row in rows)
    keys = {w[key]["id"]: key for key in STAFF if key in w}
    return {keys[row["user_id"]]: row["count"] for row in rows}


def _mailed(w: dict, mails) -> dict[str, int]:  # noqa: F811
    """Which of the club's staff got the e-mail about the queue, and the count it carried."""
    keys = {w[key]["email"]: key for key in STAFF if key in w}
    return {keys[mail["to"]]: mail["pending"] for mail in mails if mail["kind"] == "queue"}


# ----------------------------------------------------------------------------
# Requests
# ----------------------------------------------------------------------------
async def test_a_request_reaches_the_directions_that_see_it(client, factory, mails):  # noqa: F811
    w = await _world(factory, "request")
    await _ask(client, w["club"], await verified(factory, "request-p"), ministry="pathfinders")
    assert await _told(w, "PENDING_REQUESTS") == {"director": 1, "ja": 1, "dir_p": 1}
    assert _mailed(w, mails) == {"director": 1, "ja": 1, "dir_p": 1}

    mails.clear()
    await _ask(client, w["club"], await verified(factory, "request-a"), ministry="adventurers")

    # `dir_p` still has the notice of their own queue, untouched.
    assert await _told(w, "PENDING_REQUESTS") == {"director": 2, "ja": 2, "dir_a": 1, "dir_p": 1}
    assert _mailed(w, mails) == {"dir_a": 1}


async def test_a_request_for_a_ministry_says_nothing_to_another(client, factory, mails):  # noqa: F811
    w = await _world(factory, "alone")
    await _ask(client, w["club"], await verified(factory, "alone-a"), ministry="adventurers")
    assert await _told(w, "PENDING_REQUESTS") == {"director": 1, "ja": 1, "dir_a": 1}
    assert _mailed(w, mails) == {"director": 1, "ja": 1, "dir_a": 1}


async def test_a_request_without_ministry_reaches_only_the_whole_club(
    client, factory, mails  # noqa: F811
):
    w = await _world(factory, "none")
    await _ask(client, w["club"], await verified(factory, "none-asker"))
    assert await _told(w, "PENDING_REQUESTS") == {"director": 1, "ja": 1}
    assert _mailed(w, mails) == {"director": 1, "ja": 1}


async def test_a_minor_is_announced_after_consent_to_the_same_people(
    client, factory, mails  # noqa: F811
):
    w = await _world(factory, "minor")
    guardian, token = await _minor_asks(
        client, factory, mails, "minor", w["club"], ministry="adventurers"
    )
    assert await _told(w, "PENDING_REQUESTS") == {}
    assert _mailed(w, mails) == {}

    decided = await client.post(
        f"{MEMBERSHIPS}/consents/decide", json={"token": token, "decision": "APPROVE"},
        headers=guardian["headers"],
    )
    assert decided.status_code == 200, decided.text
    assert await _told(w, "PENDING_REQUESTS") == {"director": 1, "ja": 1, "dir_a": 1}
    assert _mailed(w, mails) == {"director": 1, "ja": 1, "dir_a": 1}


async def test_a_club_with_one_director_is_told_as_before(client, factory, mails):  # noqa: F811
    club = await club_with(factory, "single", ["pathfinders"])
    w = {"club": club, "director": club["director"]}
    await _ask(client, club, await verified(factory, "single-1"))
    assert await _told(w, "PENDING_REQUESTS") == _mailed(w, mails) == {"director": 1}

    mails.clear()
    await _ask(client, club, await verified(factory, "single-2"))
    assert await _told(w, "PENDING_REQUESTS") == {"director": 2}
    assert _mailed(w, mails) == {}


async def test_the_directors_who_reach_a_ministry_come_with_their_reach(factory):
    w = await _world(factory, "reaching")
    async with SessionLocal() as db:
        club = await db.get(Organization, uuid.UUID(w["club"]["id"]))
        found = await membership_service.directors_reaching(
            db, club, uuid.UUID((await _ministry("adventurers"))["id"])
        )
        assert {str(user.id) for user, _ in found} == {w[k]["id"] for k in ("director", "ja", "dir_a")}
        for user, reach in found:
            assert reach == await reach_of(db, user, club)
            assert reach.club_wide is (str(user.id) != w["dir_a"]["id"])


async def _suspend(*people: dict) -> None:
    for person in people:
        await execute(
            "UPDATE users SET status = 'SUSPENDED' WHERE id = :u", u=uuid.UUID(person["id"])
        )


async def _ministry(slug: str) -> dict:
    [row] = await fetch_all("SELECT id::text AS id FROM ministries WHERE slug = :s", s=slug)
    return row


# ----------------------------------------------------------------------------
# Requirements sent to review
# ----------------------------------------------------------------------------
@pytest.fixture
def review_mails(monkeypatch):
    sent = []

    async def club(to, name, club_name, pending, link):
        sent.append({"kind": "queue", "to": to, "pending": pending})
        return True

    async def course(to, *args):
        sent.append({"kind": "course", "to": to})
        return True

    monkeypatch.setattr(email_service, "send_pending_reviews_email", club)
    monkeypatch.setattr(email_service, "send_course_pending_reviews_email", course)
    return sent


async def _send_one(client, person: dict, honor: dict) -> None:
    enrollment = await _enroll(client, person, honor)
    sent = await _submit(client, person, enrollment["id"], 1)
    assert sent.status_code == 200, sent.text


async def test_a_submission_reaches_the_reviewers_of_its_ministry(client, factory, review_mails):
    w = await _world(factory, "review")
    honor = await _honor(factory, "review", (True,))

    await _send_one(client, w["a1"], honor)
    adventurers = {"director": 1, "ja": 1, "dir_a": 1, "ins_a": 1}
    assert await _told(w, "PENDING_REVIEWS") == adventurers
    assert _mailed(w, review_mails) == adventurers

    # What pathfinders sends is counted for them and for the whole club only.
    await _send_one(client, w["p1"], honor)
    assert await _told(w, "PENDING_REVIEWS") == {
        "director": 2, "ja": 2, "dir_a": 1, "ins_a": 1, "dir_p": 1, "ins_p": 1
    }
    await _send_one(client, w["a2"], honor)
    assert await _told(w, "PENDING_REVIEWS") == {
        "director": 3, "ja": 3, "dir_a": 2, "ins_a": 2, "dir_p": 1, "ins_p": 1
    }
    # Without a ministry, somebody is only of the whole club.
    await _send_one(client, w["n1"], honor)
    assert await _told(w, "PENDING_REVIEWS") == {
        "director": 4, "ja": 4, "dir_a": 2, "ins_a": 2, "dir_p": 1, "ins_p": 1
    }


async def test_each_reviewer_is_mailed_the_count_of_their_own_queue(client, factory, review_mails):
    w = await _world(factory, "counts")
    honor = await _honor(factory, "counts", (True,))
    await _send_one(client, w["p1"], honor)
    await execute(
        "UPDATE notification_log SET sent_at = now() - interval '13 hours'"
        " WHERE kind = 'PENDING_REVIEWS' AND entity_id = :c",
        c=w["club"]["id"],
    )
    review_mails.clear()
    await _send_one(client, w["a1"], honor)
    assert _mailed(w, review_mails) == {"director": 2, "ja": 2, "dir_a": 1, "ins_a": 1}


async def test_each_ministry_has_its_own_mail_window(client, factory, review_mails):
    w = await _world(factory, "window")
    honor = await _honor(factory, "window", (True,))
    await _send_one(client, w["p1"], honor)
    assert _mailed(w, review_mails) == {"director": 1, "ja": 1, "dir_p": 1, "ins_p": 1}

    # Inside the window of the whole club, the first of adventurers.
    review_mails.clear()
    await _send_one(client, w["a1"], honor)
    assert _mailed(w, review_mails) == {"dir_a": 1, "ins_a": 1}

    review_mails.clear()
    await _send_one(client, w["a2"], honor)
    assert _mailed(w, review_mails) == {}
    assert (await _told(w, "PENDING_REVIEWS"))["dir_a"] == 2


async def test_the_instructor_of_a_course_hears_of_the_course_and_not_of_another_ministry(
    client, factory, review_mails
):
    """`ins_p` may review `a1` as the instructor of the course: the notice of the course says so.
    The one of the club is about a queue where `a1` does not appear."""
    w = await _world(factory, "course")
    honor = await _honor(factory, "course", (True,))
    await _send_one(client, w["p1"], await _honor(factory, "course-own", (True,)))
    await _authorize(w["ins_p"]["id"], w["club"]["id"])
    course_id = uuid.uuid4()
    await execute(
        "INSERT INTO courses (id, honor_id, instructor_id, org_scope_id, title, status)"
        " VALUES (:id, :honor, :instructor, :club, 'Nudos', 'PUBLISHED')",
        id=course_id, honor=uuid.UUID(honor["id"]), instructor=uuid.UUID(w["ins_p"]["id"]),
        club=uuid.UUID(w["club"]["id"]),
    )
    enrollment = await _enroll(client, w["a1"], honor)
    await execute(
        "UPDATE honor_enrollments SET mode = 'COURSE', course_id = :c WHERE id = :e",
        c=course_id, e=uuid.UUID(enrollment["id"]),
    )
    await execute(
        "UPDATE notifications SET read_at = now() WHERE entity_id = :c", c=w["club"]["id"]
    )
    review_mails.clear()

    sent = await _submit(client, w["a1"], enrollment["id"], 1)
    assert sent.status_code == 200, sent.text
    assert await _told(w, "PENDING_REVIEWS") == {"director": 2, "ja": 2, "dir_a": 1, "ins_a": 1}
    [notice] = await fetch_all(
        "SELECT user_id::text AS user_id, count FROM notifications WHERE entity_id = :c",
        c=str(course_id),
    )
    assert (notice["user_id"], notice["count"]) == (w["ins_p"]["id"], 1)
    assert [m["to"] for m in review_mails if m["kind"] == "course"] == [w["ins_p"]["email"]]


# ----------------------------------------------------------------------------
# The name of the direction
# ----------------------------------------------------------------------------
async def _named_to_a_guardian(client, factory, mails, label: str, club: dict, **payload):  # noqa: F811
    _, token = await _minor_asks(client, factory, mails, label, club, **payload)
    preview = await client.post(f"{MEMBERSHIPS}/consents/preview", json={"token": token})
    assert preview.status_code == 200, preview.text
    return preview.json()["club"]["director_name"]


async def _named_on_a_certificate(client, issuer_: dict, member: dict, honor: dict):
    enrollment = await _enroll(client, member, honor)
    await execute(
        "UPDATE honor_enrollments SET status = 'READY', ready_at = now() WHERE id = :e",
        e=uuid.UUID(enrollment["id"]),
    )
    issued = await client.post(
        f"{ENROLLMENTS}/{enrollment['id']}/certificate",
        json={"issued_date": utcnow().date().isoformat()}, headers=issuer_["headers"],
    )
    assert issued.status_code == 201, issued.text
    return issued.json()["director_name"]


async def test_the_guardian_reads_the_direction_of_the_ministry(client, factory, mails):  # noqa: F811
    w = await _world(factory, "guardian", pathfinders_direction=False)

    async def named(label: str, **payload) -> str | None:
        return await _named_to_a_guardian(
            client, factory, mails, f"guardian-{label}", w["club"], **payload
        )

    assert await named("a", ministry="adventurers") == factory.name("guardian-dir_a")
    # No direction of its own, and no ministry: the oldest direction of the whole club.
    club_direction = factory.name("guardian-club-director")
    assert await named("p", ministry="pathfinders") == club_direction
    assert await named("n") == club_direction

    # A suspended account answers for nobody.
    await _suspend(w["dir_a"])
    assert await named("a2", ministry="adventurers") == club_direction
    await _suspend(w["director"], w["ja"])
    assert await named("a3", ministry="adventurers") is None


@pytest_asyncio.fixture
async def issuer(factory, monkeypatch):
    from app.config import settings

    organization = await factory.org("issuer", "association")
    code = f"ISS-{uuid.uuid4().hex[:12]}"
    await execute(
        "UPDATE organizations SET code = :code WHERE id = :id",
        code=code, id=uuid.UUID(organization["id"]),
    )
    monkeypatch.setattr(settings, "ISSUER_ORGANIZATION_CODE", code)


async def test_the_default_director_on_a_certificate(client, factory, issuer):
    w = await _world(factory, "cert")
    master = await factory.user("cert-master", "MASTER_GC")
    honors = iter([await _honor(factory, f"cert-{n}", (True,)) for n in range(7)])

    async def signed(issuer_: dict, member: dict) -> str | None:
        return await _named_on_a_certificate(client, issuer_, member, next(honors))

    club_direction = factory.name("cert-club-director")
    assert await signed(master, w["a1"]) == factory.name("cert-dir_a")
    assert await signed(master, w["n1"]) == club_direction
    # A direction signs with their own name.
    assert await signed(w["dir_a"], w["a1"]) == factory.name("cert-dir_a")
    assert await signed(w["ja"], w["a1"]) == factory.name("cert-ja")

    # As before, nobody suspended or not approved is named, and the next one is.
    await _suspend(w["dir_a"])
    assert await signed(master, w["a1"]) == club_direction
    await execute(
        "UPDATE users SET club_approval = 'PENDING' WHERE id = :u",
        u=uuid.UUID(w["director"]["id"]),
    )
    assert await signed(master, w["a1"]) == factory.name("cert-ja")
    await _suspend(w["director"], w["ja"])
    assert await signed(master, w["a1"]) is None


async def test_a_one_ministry_club_names_its_director_as_before(
    client, factory, mails, issuer  # noqa: F811
):
    club = await club_with(factory, "only", ["adventurers"])
    member = await staff(factory, "only-member", club, "STUDENT")
    master = await factory.user("only-master", "MASTER_GC")
    director = factory.name("only-director")
    # `adventurers` is the club's only ministry; `pathfinders`, one the club no longer has.
    for slug in ("adventurers", "pathfinders"):
        await execute(
            "UPDATE club_memberships SET ministry_id = :m WHERE user_id = :u",
            m=uuid.UUID((await _ministry(slug))["id"]), u=uuid.UUID(club["director"]["id"]),
        )
        label = f"only-{slug}"
        named = await _named_to_a_guardian(client, factory, mails, label, club)
        assert named == director, slug
        # A request to a club of one ministry is born in it: one without it is older.
        await execute(
            "UPDATE club_memberships SET ministry_id = NULL"
            " WHERE club_id = :c AND status = 'PENDING_CONSENT'", c=uuid.UUID(club["id"]),
        )
        token = [m for m in mails if m["kind"] == "consent"][-1]["link"].rsplit("=", 1)[1]
        preview = await client.post(f"{MEMBERSHIPS}/consents/preview", json={"token": token})
        assert preview.json()["club"]["director_name"] == director, slug
        honor = await _honor(factory, label, (True,))
        assert await _named_on_a_certificate(client, master, member, honor) == director, slug
