"""Carpeta de la clase — who reads a class folder and who gives a verdict on it (D1, D8)."""
import uuid
from datetime import date, timedelta

from sqlalchemy import event, select

from app import rbac
from app.config import settings
from app.db import SessionLocal, engine
from app.models import HonorEnrollment, Organization, RequirementProgress, User
from app.people import is_minor_user, minor_condition
from app.security import CLUB_APPROVED_BY_CLUB, utcnow
from app.services.portfolio import may_reopen
from tests.conftest import fetch_all, module_factory, requires_db
from tests.folder_helpers import ENROLLMENTS, class_world, enroll_class
from tests.join_helpers import execute
from tests.reach_helpers import into_unit, staff
from tests.test_notifications import _inbox, mails  # noqa: F401 (mails: fixture)
from tests.test_portfolio import (  # noqa: F401 (r2: fixture)
    _add_evidence,
    _enroll,
    _honor,
    _review,
    _submit,
    r2,
)

factory = module_factory("folderaccess")

QUEUE = "/api/v1/portfolio/review/queue"
PORTFOLIO_OF = "/api/v1/portfolio/users"


async def _reads(client, viewer, enrollment_id, evidence_id) -> set[int]:
    paths = (f"{ENROLLMENTS}/{enrollment_id}", f"{ENROLLMENTS}/{enrollment_id}/evidence",
             f"/api/v1/portfolio/evidences/{evidence_id}/url")
    headers = viewer["headers"] if viewer else None
    return {(await client.get(path, headers=headers)).status_code for path in paths}


async def _get(client, viewer, enrollment_id):
    return await client.get(f"{ENROLLMENTS}/{enrollment_id}", headers=viewer["headers"])


async def _sent(client, member, card, position=1) -> None:
    response = await _submit(client, member, card["id"], position)
    assert response.status_code == 200, response.text


async def _queue(client, viewer, **params) -> list[dict]:
    response = await client.get(QUEUE, params=params, headers=viewer["headers"])
    assert response.status_code == 200, response.text
    return response.json()


async def _queued(client, viewer) -> list[str]:
    return sorted(row["enrollment_id"] for row in await _queue(client, viewer))


async def _lead(unit_id: str, person: dict | None) -> None:
    await execute("UPDATE club_units SET counselor_id = :c WHERE id = :u",
                  c=uuid.UUID(person["id"]) if person else None, u=uuid.UUID(unit_id))


def _enforce_letters(monkeypatch) -> None:
    monkeypatch.setattr(
        settings, "LEADER_VERIFICATION_ENFORCED_FROM", utcnow().date() - timedelta(days=1)
    )


# ----------------------------------------------------------------------------
# Reading and giving a verdict
# ----------------------------------------------------------------------------
@requires_db
async def test_who_reads_a_class_folder(client, factory, r2):  # noqa: F811
    w = await class_world(factory, "reads")
    card = await enroll_class(client, w["a1"], w["program"])
    photo = await _add_evidence(client, r2, w["a1"], card["id"], 1)
    for key in ("a1", "guardian", "cou_a", "ins_a", "dir_a", "director", "admin"):
        assert await _reads(client, w[key], card["id"], photo["id"]) == {200}, key
    for key in ("a2", "waiting", "cou_p", "sec_a", "x1"):
        assert await _reads(client, w[key], card["id"], photo["id"]) == {403}, key
    assert await _reads(client, None, card["id"], photo["id"]) == {401}


@requires_db
async def test_who_gives_a_verdict(client, factory):
    w = await class_world(factory, "verdicts")
    card = await enroll_class(client, w["a1"], w["program"])
    assert (await _submit(client, w["a1"], card["id"], 1)).status_code == 200
    for key in ("a1", "guardian", "a2", "cou_p", "sec_a", "admin", "x1"):
        assert (await _review(client, w[key], card["id"], 1)).status_code == 403, key
    back = await _review(client, w["cou_a"], card["id"], 1, "INCOMPLETE", "Falta la fecha")
    assert back.status_code == 200
    assert back.json()["permissions"] == {"is_owner": False, "can_review": True, "can_issue": False,
                                          "can_view_portfolio": False}
    mine = (await client.get(f"{ENROLLMENTS}/{card['id']}", headers=w["a1"]["headers"])).json()
    assert mine["requirements"][0]["review_note"] == "Falta la fecha"
    assert (await _review(client, w["cou_a"], card["id"], 1, "INCOMPLETE")).status_code == 422
    for key in ("cou_a", "ins_a", "dir_a"):
        assert (await _submit(client, w["a1"], card["id"], 1)).status_code == 200
        assert (await _review(client, w[key], card["id"], 1)).status_code == 200, key
        assert (await _review(client, w["director"], card["id"], 1, "INCOMPLETE", "x")).status_code == 200


@requires_db
async def test_the_rest_of_the_portfolio_stays_closed(client, factory):
    w = await class_world(factory, "closed")
    card = await enroll_class(client, w["a1"], w["program"])
    honor = await _enroll(client, w["a1"], await _honor(factory, "closed-honor"))
    await _sent(client, w["a1"], card)
    await _sent(client, w["a1"], honor)
    headers = w["cou_a"]["headers"]
    whole = f"{PORTFOLIO_OF}/{w['a1']['id']}"

    assert (await _get(client, w["cou_a"], card["id"])).status_code == 200
    assert (await client.get(whole, headers=headers)).status_code == 403
    assert (await _review(client, w["cou_a"], card["id"], 1)).status_code == 200
    assert (await client.get(whole, headers=headers)).status_code == 403

    assert (await _get(client, w["cou_a"], honor["id"])).status_code == 403
    assert (await _review(client, w["cou_a"], honor["id"], 1)).status_code == 403
    albums = await client.get("/api/v1/portfolio/albums", params={"user_id": w["a1"]["id"]},
                              headers=headers)
    assert albums.status_code == 404
    issue = await client.post(f"{ENROLLMENTS}/{card['id']}/certificate",
                              json={"issued_date": "2026-09-22"}, headers=headers)
    assert issue.status_code == 403
    invest = await client.post(
        f"/api/v1/clubs/{w['club']['id']}/classes/{w['program']['id']}/invest",
        json={"enrollment_ids": [card["id"]]}, headers=headers)
    assert invest.status_code == 403


@requires_db
async def test_who_may_open_the_whole_portfolio(client, factory):
    w = await class_world(factory, "whole")
    card = await enroll_class(client, w["a1"], w["program"])
    for key, expected in (("cou_a", False), ("a1", True), ("guardian", True), ("ins_a", True),
                          ("dir_a", True), ("director", True), ("admin", True)):
        seen = (await _get(client, w[key], card["id"])).json()
        assert seen["permissions"]["can_view_portfolio"] is expected, key
        whole = await client.get(f"{PORTFOLIO_OF}/{w['a1']['id']}", headers=w[key]["headers"])
        assert (whole.status_code == 200) is expected, (key, whole.status_code)


# ----------------------------------------------------------------------------
# Reopening
# ----------------------------------------------------------------------------
@requires_db
async def test_a_counselor_reopens_only_what_they_signed(client, factory):
    w = await class_world(factory, "reopen")
    card = await enroll_class(client, w["a1"], w["program"])
    for position, signer in ((1, "cou_a"), (2, "director")):
        assert (await _submit(client, w["a1"], card["id"], position)).status_code == 200
        assert (await _review(client, w[signer], card["id"], position)).status_code == 200
    # position 4 completed itself: no reviewer
    await execute("UPDATE requirement_progress SET status = 'COMPLETE', completed_via = 'HOURS'"
                  " WHERE enrollment_id = :e AND requirement_position = 4", e=uuid.UUID(card["id"]))
    # positions 1-4: signed by the counselor, by the director, still pending, completed itself
    for key, expected in (("cou_a", [True, False, False, False]), ("ins_a", [True, True, False, True]),
                          ("director", [True, True, False, True]), ("a1", [False] * 4),
                          ("guardian", [False] * 4), ("admin", [False] * 4)):
        seen = (await client.get(f"{ENROLLMENTS}/{card['id']}", headers=w[key]["headers"])).json()
        assert [r["can_reopen"] for r in seen["requirements"]] == expected, key
    assert (await _review(client, w["cou_a"], card["id"], 1, "INCOMPLETE", "x")).status_code == 200
    for position in (2, 4):
        denied = await _review(client, w["cou_a"], card["id"], position, "INCOMPLETE", "x")
        assert (denied.status_code, denied.json()["detail"]) == (403, "reopen_not_allowed")
    assert (await _review(client, w["ins_a"], card["id"], 2, "INCOMPLETE", "x")).status_code == 200


@requires_db
async def test_nobody_reopens_a_frozen_folder(client, factory):
    w = await class_world(factory, "frozen")
    card = await enroll_class(client, w["a1"], w["program"])
    await _sent(client, w["a1"], card)
    assert (await _review(client, w["cou_a"], card["id"], 1)).status_code == 200
    await execute("UPDATE honor_enrollments SET status = 'CERTIFIED', certified_at = now()"
                  " WHERE id = :e", e=uuid.UUID(card["id"]))
    for key in ("cou_a", "director"):
        seen = (await _get(client, w[key], card["id"])).json()
        assert [r["can_reopen"] for r in seen["requirements"]] == [False] * 4, key
        verdict = await _review(client, w[key], card["id"], 1, "INCOMPLETE", "x")
        assert verdict.status_code == 409, key


def test_may_reopen_in_a_course():
    signer, other = User(id=uuid.uuid4()), User(id=uuid.uuid4())
    enrollment = HonorEnrollment(mode="COURSE", status="IN_PROGRESS")
    progress = RequirementProgress(status="COMPLETE", reviewed_by_id=signer.id)

    def ask(actor, course_reviewer=False):
        return may_reopen(actor, enrollment, progress, reviews=True, follows=False,
                          course_reviewer=course_reviewer)

    assert ask(other) is False
    assert ask(signer) is True
    assert ask(other, course_reviewer=True) is True


# ----------------------------------------------------------------------------
# The limits of the counselor
# ----------------------------------------------------------------------------
@requires_db
async def test_nobody_signs_their_own_folder(client, factory):
    w = await class_world(factory, "own")
    await into_unit(w["cou_a"], w["ua"])
    card = await enroll_class(client, w["cou_a"], w["program"])
    await _sent(client, w["cou_a"], card)
    seen = (await _get(client, w["cou_a"], card["id"])).json()
    assert seen["permissions"] == {"is_owner": True, "can_review": False, "can_issue": False,
                                   "can_view_portfolio": True}
    assert (await _review(client, w["cou_a"], card["id"], 1)).status_code == 403
    assert await _queued(client, w["cou_a"]) == []


@requires_db
async def test_a_minor_needs_the_church_letter(client, factory, monkeypatch):
    w = await class_world(factory, "letter")
    await into_unit(w["a2"], w["ua"])
    minor = await enroll_class(client, w["a1"], w["program"])
    adult = await enroll_class(client, w["a2"], w["program"])
    for person, card in ((w["a1"], minor), (w["a2"], adult)):
        await _sent(client, person, card, 1)
        await _sent(client, person, card, 2)
    _enforce_letters(monkeypatch)

    assert (await _get(client, w["cou_a"], minor["id"])).status_code == 403
    assert (await _review(client, w["cou_a"], minor["id"], 1)).status_code == 403
    assert (await _get(client, w["cou_a"], adult["id"])).status_code == 200
    assert (await _review(client, w["cou_a"], adult["id"], 1)).status_code == 200
    assert await _queued(client, w["cou_a"]) == [adult["id"]]

    await execute("UPDATE users SET child_protection_completed = true, leader_verified_until = :d"
                  " WHERE id = :u", d=utcnow().date() + timedelta(days=1),
                  u=uuid.UUID(w["cou_a"]["id"]))
    for card in (minor, adult):
        assert (await _get(client, w["cou_a"], card["id"])).status_code == 200
    assert set(await _queued(client, w["cou_a"])) == {minor["id"], adult["id"]}
    for card in (minor, adult):
        assert (await _review(client, w["cou_a"], card["id"], 2)).status_code == 200


@requires_db
async def test_the_unit_of_today_decides(client, factory):
    w = await class_world(factory, "today")
    card = await enroll_class(client, w["a1"], w["program"])
    await _sent(client, w["a1"], card)
    assert (await _get(client, w["cou_a"], card["id"])).status_code == 200
    await into_unit(w["a1"], w["u0"])
    assert (await _get(client, w["cou_a"], card["id"])).status_code == 403
    assert (await _review(client, w["cou_a"], card["id"], 1)).status_code == 403
    await into_unit(w["a1"], w["ua"])
    assert (await _get(client, w["cou_a"], card["id"])).status_code == 200
    await _lead(w["ua"], None)
    assert (await _get(client, w["cou_a"], card["id"])).status_code == 403


@requires_db
async def test_whoever_leads_the_unit_is_its_counselor(client, factory):
    w = await class_world(factory, "leads")
    card = await enroll_class(client, w["a1"], w["program"])
    newcomer = await staff(factory, "leads-newcomer", w["club"], "INSTRUCTOR", "adventurers")
    await execute("UPDATE users SET verification_status = 'PENDING' WHERE id = :u",
                  u=uuid.UUID(newcomer["id"]))
    for position, person in ((1, w["sec_a"]), (2, newcomer)):
        assert (await _get(client, person, card["id"])).status_code == 403
        await _lead(w["ua"], person)
        await _sent(client, w["a1"], card, position)
        assert (await _get(client, person, card["id"])).status_code == 200
        assert (await _review(client, person, card["id"], position)).status_code == 200


# ----------------------------------------------------------------------------
# The queue, and the rule written twice
# ----------------------------------------------------------------------------
@requires_db
async def test_the_queue_of_a_counselor(client, factory):
    w = await class_world(factory, "queue")
    honor = await _enroll(client, w["a1"], await _honor(factory, "queue-honor"))
    await _sent(client, w["a1"], honor)
    cards = {}
    for key in ("a1", "a2", "p1"):
        cards[key] = await enroll_class(client, w[key], w["program"])
        await _sent(client, w[key], cards[key])

    assert await _queued(client, w["cou_a"]) == [cards["a1"]["id"]]
    assert await _queued(client, w["cou_p"]) == [cards["p1"]["id"]]
    refused = await client.get(QUEUE, headers=w["sec_a"]["headers"])
    assert refused.status_code == 403
    assert refused.json()["detail"] == "Solo los revisores de un club aprobado tienen cola de revisión"
    assert await _queued(client, w["director"]) == sorted(
        [honor["id"], *(card["id"] for card in cards.values())])

    await execute("UPDATE honor_enrollments SET status = 'READY', ready_at = now() WHERE id = :e",
                  e=uuid.UUID(cards["a1"]["id"]))
    ready = await _queue(client, w["cou_a"], status="READY")
    assert [(row["enrollment_id"], row["can_issue"]) for row in ready] == [(cards["a1"]["id"], False)]


@requires_db
async def test_the_condition_and_the_function_agree(client, factory, monkeypatch):
    w = await class_world(factory, "agree")
    # In the unit but out of reach: of no ministry, and attached to another club by now.
    moved = await staff(factory, "agree-moved", w["club"], "STUDENT", "adventurers")
    for person in (w["cou_a"], w["n1"], moved):
        await into_unit(person, w["ua"])
    cards = {}
    for key, person in (*((k, w[k]) for k in ("a1", "a2", "p1", "n1", "cou_a", "x1")),
                        ("moved", moved)):
        cards[key] = (await enroll_class(client, person, w["program"]))["id"]
    await _enroll(client, w["a1"], await _honor(factory, "agree-honor"))
    await execute("UPDATE users SET organization_id = (SELECT organization_id FROM users"
                  " WHERE id = :x) WHERE id = :u",
                  x=uuid.UUID(w["x1"]["id"]), u=uuid.UUID(moved["id"]))
    everyone = [uuid.UUID(person["id"]) for person in
                (*(w[k] for k in ("a1", "a2", "p1", "n1", "cou_a", "x1")), moved)]

    async def followed(key: str) -> set[str]:
        async with SessionLocal() as db:
            actor = await db.get(User, uuid.UUID(w[key]["id"]))
            club = await db.get(Organization, uuid.UUID(w["club"]["id"]))
            enrollments = (await db.execute(
                select(HonorEnrollment).where(HonorEnrollment.user_id.in_(everyone))
            )).scalars().all()
            assert len(enrollments) == len(everyone) + 1
            one_by_one = {str(e.id) for e in enrollments if await rbac.can_follow_class(db, actor, e)}
            condition = await rbac.followed_classes(db, actor, club)
            if condition is None:
                assert one_by_one == set()
                return set()
            stmt = (select(HonorEnrollment.id).join(User, User.id == HonorEnrollment.user_id)
                    .where(condition))
            assert {str(i) for i in (await db.execute(stmt)).scalars()} == one_by_one, key
            return one_by_one

    expected = {"cou_a": {cards["a1"]}, "cou_p": {cards["p1"]}, "sec_a": set(), "director": set()}
    for key, ids in expected.items():
        assert await followed(key) == ids, key
    _enforce_letters(monkeypatch)                 # `a1` is a minor, `p1` is not
    for key, ids in {**expected, "cou_a": set()}.items():
        assert await followed(key) == ids, key


async def test_a_course_is_not_the_counselors():
    actor = User(id=uuid.uuid4(), organization_id=uuid.uuid4())
    enrollment = HonorEnrollment(user_id=uuid.uuid4(), program_id=uuid.uuid4(), mode="COURSE")
    # `mode` alone answers: no session to ask anything else
    assert await rbac.can_follow_class(None, actor, enrollment) is False


@requires_db
async def test_minor_condition_is_is_minor_user(factory):
    leap = date(2028, 2, 29)
    now = utcnow().date()

    def born(today: date, days: int) -> date:
        try:
            birthday = today.replace(year=today.year - 18)
        except ValueError:
            birthday = date(today.year - 18, 2, 28)
        return birthday + timedelta(days=days)

    ids = []
    for index, (birth_date, declared) in enumerate(
        [(born(today, days), False) for today in (now, leap) for days in (-1, 0, 1)]
        + [(None, False), (None, True), (date(1980, 1, 1), True)]
    ):
        user = await factory.user(f"age-{index}", is_minor=declared)
        ids.append(uuid.UUID(user["id"]))
        await execute("UPDATE users SET birth_date = :b WHERE id = :u", b=birth_date, u=ids[-1])

    async with SessionLocal() as db:
        users = (await db.execute(select(User).where(User.id.in_(ids)))).scalars().all()
        for today in (None, now, leap):
            minors = {user.id for user in users if is_minor_user(user, today)}
            assert 0 < len(minors) < len(users)
            for condition, expected in ((minor_condition(today), minors),
                                        (~minor_condition(today), set(ids) - minors)):
                stmt = select(User.id).where(User.id.in_(ids), condition)
                assert set((await db.execute(stmt)).scalars()) == expected, today


# ----------------------------------------------------------------------------
# The matrix: whose folder the viewer may open
# ----------------------------------------------------------------------------
async def _openable(client, viewer, w) -> dict[str, bool]:
    """`can_open_folder` by user id, as `viewer` reads the matrix of the class."""
    response = await client.get(
        f"/api/v1/clubs/{w['club']['id']}/classes/{w['program']['id']}/matrix",
        headers=viewer["headers"])
    assert response.status_code == 200, response.text
    return {m["user"]["id"]: m["can_open_folder"] for m in response.json()["members"]}


@requires_db
async def test_whose_folder_opens_from_the_matrix(client, factory):
    w = await class_world(factory, "matrix")
    leader = await staff(factory, "matrix-leader", w["club"], "CLUB_SECRETARY")
    await _lead(w["up"], leader)
    await into_unit(w["cou_a"], w["ua"])
    for key in ("a1", "a2", "p1", "n1", "cou_a", "sec_a"):
        await enroll_class(client, w[key], w["program"])

    async def rows(viewer) -> dict[str, bool]:
        seen = await _openable(client, viewer, w)
        return {key: seen[w[key]["id"]] for key in ("a1", "a2", "p1", "n1", "cou_a", "sec_a")
                if w[key]["id"] in seen}

    adventurers = {"a1": True, "a2": True, "cou_a": True, "sec_a": True}
    assert await rows(w["director"]) == {**adventurers, "p1": True, "n1": True}
    assert await rows(w["dir_a"]) == adventurers
    assert await rows(w["ins_a"]) == adventurers
    # A counselor reads their units only; their own card is theirs to read.
    assert await rows(w["cou_a"]) == {"a1": True, "cou_a": True}
    # The whole club in the matrix, one unit in the folders.
    assert await rows(leader) == {"a1": False, "a2": False, "p1": True, "n1": False,
                                  "cou_a": False, "sec_a": False}
    # No unit: nobody's folder but their own.
    assert await rows(w["sec_a"]) == {"a1": False, "a2": False, "cou_a": False, "sec_a": True}


@requires_db
async def test_the_matrix_says_what_the_folder_answers(client, factory, monkeypatch):
    w = await class_world(factory, "same")
    # A member of the club whose account is attached to another one by now.
    moved = await staff(factory, "same-moved", w["club"], "STUDENT", "adventurers")
    cards = {}
    for person in (*(w[key] for key in ("a1", "a2", "p1", "n1", "cou_a", "sec_a")), moved):
        cards[person["id"]] = (await enroll_class(client, person, w["program"]))["id"]
    await execute("UPDATE users SET organization_id = (SELECT organization_id FROM users"
                  " WHERE id = :x) WHERE id = :u",
                  x=uuid.UUID(w["x1"]["id"]), u=uuid.UUID(moved["id"]))
    # A director the club itself named has no grace period: only the letter counts.
    await execute("UPDATE users SET club_approval_via = :via WHERE id = :u",
                  via=CLUB_APPROVED_BY_CLUB, u=uuid.UUID(w["dir_a"]["id"]))
    # The club hangs from a zone, so its coordinator reads the matrix.
    [club] = await fetch_all("SELECT parent_id FROM organizations WHERE id = :c",
                             c=uuid.UUID(w["club"]["id"]))
    zone = await factory.org("same-zone", "zone", {
        "id": str(club["parent_id"]), "path": w["club"]["path"].rsplit(".", 1)[0]})
    await execute("UPDATE organizations SET parent_id = :z, path = text2ltree(:path) WHERE id = :c",
                  z=uuid.UUID(zone["id"]), c=uuid.UUID(w["club"]["id"]),
                  path=f"{zone['path']}.{uuid.UUID(w['club']['id']).hex}")
    coordinator = await factory.user("same-coordinator", "COORDINATOR_ZONE", zone["id"])
    leader = await staff(factory, "same-leader", w["club"], "CLUB_SECRETARY")
    newcomer = await staff(factory, "same-newcomer", w["club"], "INSTRUCTOR", "adventurers")
    await execute("UPDATE users SET verification_status = 'PENDING' WHERE id = :u",
                  u=uuid.UUID(newcomer["id"]))
    parent = await staff(factory, "same-parent", w["club"], "CLUB_SECRETARY")
    for child in ("a1", "a2"):                    # `a2` is of age: it opens nothing
        await execute("UPDATE users SET birth_date = :b WHERE id = :u", u=uuid.UUID(w[child]["id"]),
                      b=date(1990, 1, 1) if child == "a2" else None)
        await execute("INSERT INTO guardianships (guardian_id, child_id, consent_status)"
                      " VALUES (:g, :c, 'APPROVED')",
                      g=uuid.UUID(parent["id"]), c=uuid.UUID(w[child]["id"]))
    unapproved = await staff(factory, "same-unapproved", w["club"], "CLUB_SECRETARY")
    await execute("INSERT INTO guardianships (guardian_id, child_id, consent_status)"
                  " VALUES (:g, :c, 'PENDING')",
                  g=uuid.UUID(unapproved["id"]), c=uuid.UUID(w["a1"]["id"]))
    await _lead(w["ua"], leader)
    master = await factory.user("same-master", "MASTER_GC")
    viewers = {**{key: w[key] for key in ("director", "dir_a", "ins_a", "cou_a", "cou_p", "sec_a", "admin")},
               "leader": leader, "newcomer": newcomer, "parent": parent, "unapproved": unapproved,
               "coordinator": coordinator, "master": master}

    async def agreed() -> dict[str, set[str]]:
        opens = {}
        for key, viewer in viewers.items():
            seen = await _openable(client, viewer, w)
            for user_id, expected in seen.items():
                answer = await client.get(f"{ENROLLMENTS}/{cards[user_id]}", headers=viewer["headers"])
                assert answer.status_code == (200 if expected else 403), (key, user_id)
            opens[key] = {user_id for user_id, opened in seen.items() if opened}
        return opens

    opens = await agreed()
    assert opens["leader"] == opens["parent"] == {w["a1"]["id"]}
    assert opens["newcomer"] == opens["unapproved"] == set()
    assert opens["master"] == set(cards)
    assert (opens["coordinator"] == opens["admin"] == opens["director"]
            == set(cards) - {moved["id"]})
    adventurers = {w[key]["id"] for key in ("a1", "a2", "cou_a", "sec_a")}
    assert opens["dir_a"] == adventurers
    _enforce_letters(monkeypatch)                 # both still see the minor's row
    opens = await agreed()
    assert opens["leader"] == set()
    assert opens["dir_a"] == adventurers - {w["a1"]["id"]}


@requires_db
async def test_the_matrix_asks_the_same_for_any_number_of_members(client, factory):
    w = await class_world(factory, "cost")
    leader = await staff(factory, "cost-leader", w["club"], "CLUB_SECRETARY", "adventurers")
    await _lead(w["ua"], leader)

    async def statements(viewer, members: int) -> int:
        seen = []

        def count(conn, cursor, statement, *args):
            seen.append(statement)

        event.listen(engine.sync_engine, "before_cursor_execute", count)
        try:
            assert len(await _openable(client, viewer, w)) == members
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", count)
        return len(seen)

    for key in ("a1", "a2"):
        await enroll_class(client, w[key], w["program"])
    viewers = (w["dir_a"], leader, w["admin"])
    few = [await statements(viewer, 2) for viewer in viewers]
    for index in range(6):
        person = await staff(factory, f"cost-{index}", w["club"], "STUDENT", "adventurers")
        if index % 2:
            await into_unit(person, w["ua"])
        await enroll_class(client, person, w["program"])
    assert [await statements(viewer, 8) for viewer in viewers] == few


# ----------------------------------------------------------------------------
# The notice
# ----------------------------------------------------------------------------
@requires_db
async def test_the_counselor_hears_in_the_bell_only(client, factory, mails):  # noqa: F811
    w = await class_world(factory, "bell")
    club_name = factory.name("bell-club")
    honor = await _enroll(client, w["a1"], await _honor(factory, "bell-honor"))
    await _sent(client, w["a1"], honor)
    assert await _inbox(client, w["cou_a"]) == []

    card = await enroll_class(client, w["a1"], w["program"])
    await _sent(client, w["a1"], card, 1)
    await _sent(client, w["a1"], card, 2)
    [notice] = await _inbox(client, w["cou_a"], unread="true")
    assert (notice["kind"], notice["count"]) == ("PENDING_REVIEWS", 2)
    assert notice["data"] == {"club": club_name, "pending": 2}
    assert notice["link"] == f"/portfolio/enrollments/{card['id']}"
    assert await _inbox(client, w["cou_p"]) == []
    assert await fetch_all("SELECT id FROM notification_log WHERE user_id = :u",
                           u=uuid.UUID(w["cou_a"]["id"])) == []
    assert w["cou_a"]["email"] not in {mail["to"] for mail in mails}

    # The direction, as always: its whole queue, its own link, one e-mail in the window.
    [direction] = await _inbox(client, w["director"], unread="true")
    assert (direction["count"], direction["link"]) == (3, "/panel")
    assert [mail["args"][2] for mail in mails if mail["to"] == w["director"]["email"]] == [1]

    # Whoever already hears it as a reviewer of the club hears it once.
    await _lead(w["ua"], w["ins_a"])
    await _sent(client, w["a1"], card, 4)
    [only] = await _inbox(client, w["ins_a"])
    assert (only["count"], only["link"]) == (4, "/panel")


@requires_db
async def test_no_notice_about_a_minor_without_the_letter(client, factory, mails, monkeypatch):  # noqa: F811
    w = await class_world(factory, "hush")
    await into_unit(w["a2"], w["ua"])
    minor = await enroll_class(client, w["a1"], w["program"])
    adult = await enroll_class(client, w["a2"], w["program"])
    _enforce_letters(monkeypatch)
    await _sent(client, w["a2"], adult)
    before = await _inbox(client, w["cou_a"])
    assert [(n["count"], n["link"]) for n in before] == [(1, f"/portfolio/enrollments/{adult['id']}")]
    await _sent(client, w["a1"], minor)
    assert await _inbox(client, w["cou_a"]) == before
