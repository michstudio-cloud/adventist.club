"""The net of the direction by ministry: every route of the club, called by the director of one
ministry about a row of another (D3, D4, D10).

`TABLE` is the sweep: one `Row` per call. A route added later under a club fails
`test_the_sweep_names_every_club_route` until it is in `TABLE` or, with its reason, in
`NOT_STAFF`. When a row fails, the hole is in the route, not in the table.

That guard sees only the routes with a club in their path. The staff's routes outside it (a
portfolio, an exam, an hours log) are covered by the PERSON rows, added by hand. And a wrong
counter is not seen here: counters are tested in each task's own file."""
import json
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta

from app.main import app
from app.security import utcnow
from tests.conftest import auth_headers, fetch_all, fetch_one, module_factory, requires_db
from tests.join_helpers import execute, mails, verified  # noqa: F401 (mails: fixture)
from tests.reach_helpers import into_unit, staff, unit, world
from tests.test_club_classes import _program
from tests.test_portfolio import _honor
from tests.test_portfolio import r2 as private_r2  # noqa: F401 (fixture)
from tests.test_reach_person import _furnish

factory = module_factory("ministrysweep")

API = "/api/v1"
CLUB = f"{API}/clubs/{{club_id}}"
MEMBER = f"{CLUB}/members/{{membership_id}}"
REQUEST = f"{CLUB}/requests/{{membership_id}}"
INVITATION = f"{CLUB}/invitations/{{invitation_id}}"
UNIT = f"{CLUB}/units/{{unit_id}}"
OFFICER = f"{CLUB}/officers/{{officer_id}}"
MEETING = f"{CLUB}/meetings/{{meeting_id}}"
PLAN = f"{MEETING}/units/{{unit_id}}/plan"
ITEM = f"{MEETING}/plan/{{plan_item_id}}"
CLASS = f"{CLUB}/classes/{{program_id}}"
MEDIA = f"{API}/media/clubs/{{club_id}}"
NODE = f"{API}/org-nodes/clubs/{{club_id}}"
PORTFOLIO = f"{API}/portfolio"
EXAMS = f"{API}/exams"
LOGS = f"{API}/activity/logs"

CLUB_WIDE_ONLY = "club_wide_only"
NO_MEMBERSHIP = (404, "Membresía no encontrada en este club")
NO_INVITATION = (404, "Invitación no encontrada en este club")
NO_UNIT = (404, "Unidad no encontrada en este club")
NO_OFFICER = (404, "Cargo no encontrado en este club")
NO_MEETING = (404, "Reunión no encontrada en este club")
UNIT_ELSEWHERE = (400, "Esa unidad no es de este club o ya está archivada.")
REFUSED = (403, CLUB_WIDE_ONLY)

ROW, BULK, LIST, PERSON, WHOLE = "a row by id", "a bulk write", "a list", "a person", "the club"

SHEET = {
    "points_enabled": False,
    "punctuality_points": 1,
    "marks": [
        {"key": "uniforme", "label": "Uniforme", "points": 2, "enabled": True},
        {"key": "biblia", "label": "Biblia", "points": 2, "enabled": True},
        {"key": "cuota", "label": "Cuota", "points": 0, "enabled": True},
    ],
}


def _today() -> str:
    return utcnow().date().isoformat()


def _image() -> dict:
    return {"file": ("image.png", b"not an image", "image/png")}


@dataclass(frozen=True)
class Row:
    """One call. `route` is the path as the application declares it; its ids, and those of
    `body` and `params`, are read from a target: `p` (pathfinders) or its twin `x` (another
    club). `at`: an id of the path that is another key of the target."""

    kind: str
    method: str
    route: str
    body: Callable[[dict], dict] | None = None
    params: Callable[[dict], dict] | None = None
    at: dict[str, str] = field(default_factory=dict)
    files: Callable[[], dict] | None = None
    # ROW: (status, detail). BULK: the answer, from the target.
    expected: tuple[int, str] | Callable[[dict], dict] | None = None
    # A list asked for a page that has nobody of the ministry either.
    empty: bool = False
    # What the direction of the whole club gets, when it is a 404 by another rule.
    director: tuple[int, str] | None = None

    def url(self, target: dict) -> str:
        return re.sub(
            r"\{(\w+)\}", lambda name: target[self.at.get(name[1], name[1])], self.route
        )

    def __str__(self) -> str:
        return " ".join(
            [self.method, self.route.removeprefix(API)]
            + [f"{name}={key}" for name, key in self.at.items()]
        )

    async def call(self, client, person: dict, target: dict):
        return await client.request(
            self.method,
            self.url(target),
            json=self.body(target) if self.body else None,
            params=self.params(target) if self.params else None,
            files=self.files() if self.files else None,
            headers=person["headers"],
        )


def _entries(key: str, **more) -> Callable[[dict], dict]:
    return lambda t: {"entries": [{"membership_id": t[key], "status": "PRESENT", **more}]}


# The order matters to the direction of the whole club, for whom everything goes through: reads
# first, and whoever is removed last.
TABLE = [
    # -- lists ---------------------------------------------------------------------------------
    Row(LIST, "GET", f"{CLUB}/members"),
    Row(LIST, "GET", f"{CLUB}/members", params=lambda t: {"unit_id": t["unit_id"]}, empty=True),
    Row(LIST, "GET", f"{CLUB}/members", params=lambda t: {"status": "PENDING_APPROVAL"}),
    Row(LIST, "GET", f"{CLUB}/members/export.csv"),
    Row(LIST, "GET", f"{CLUB}/requests"),
    Row(LIST, "GET", f"{CLUB}/invitations"),
    Row(LIST, "GET", f"{CLUB}/units"),
    Row(LIST, "GET", f"{CLUB}/officers"),
    Row(LIST, "GET", f"{CLUB}/officers", params=lambda t: {"include_closed": True}),
    Row(LIST, "GET", f"{CLUB}/meetings"),
    Row(LIST, "GET", f"{CLUB}/attendance/summary"),
    Row(LIST, "GET", f"{CLUB}/service-hours"),
    Row(LIST, "GET", f"{CLUB}/xp"),
    Row(LIST, "GET", f"{CLUB}/score"),
    Row(LIST, "GET", f"{CLUB}/classes"),
    # A class of adventurers in which the club direction enrolled somebody of pathfinders.
    Row(LIST, "GET", f"{CLASS}/matrix"),
    Row(LIST, "GET", f"{API}/users", params=lambda t: {"organization_id": t["club_id"]}),
    Row(LIST, "GET", f"{PORTFOLIO}/review/queue", params=lambda t: {"status": "SUBMITTED"}),
    Row(LIST, "GET", f"{PORTFOLIO}/review/queue", params=lambda t: {"status": "READY"}),
    Row(LIST, "GET", f"{API}/activity/queue"),
    # -- one person ----------------------------------------------------------------------------
    Row(PERSON, "GET", f"{API}/users/{{user_id}}"),
    Row(PERSON, "GET", f"{API}/users/{{user_id}}/attendance",
        params=lambda t: {"club_id": t["club_id"]}),
    Row(PERSON, "GET", f"{API}/users/{{user_id}}/agenda",
        params=lambda t: {"club_id": t["club_id"]}),
    Row(PERSON, "GET", f"{API}/users/{{user_id}}/xp"),
    Row(PERSON, "GET", f"{API}/profiles/{{handle}}"),
    Row(PERSON, "GET", f"{PORTFOLIO}/users/{{user_id}}"),
    Row(PERSON, "GET", f"{PORTFOLIO}/enrollments/{{enrollment_id}}"),
    Row(PERSON, "GET", f"{PORTFOLIO}/evidences/{{evidence_id}}/url"),
    Row(PERSON, "GET", f"{PORTFOLIO}/enrollments/{{enrollment_id}}/evidence"),
    Row(PERSON, "GET", f"{PORTFOLIO}/albums", params=lambda t: {"user_id": t["user_id"]}),
    Row(PERSON, "GET", f"{EXAMS}/enrollments/{{exam_enrollment_id}}"),
    Row(PERSON, "GET", f"{EXAMS}/attempts/{{attempt_id}}"),
    Row(PERSON, "GET", LOGS, params=lambda t: {"user_id": t["user_id"]}),
    Row(PERSON, "POST", f"{PORTFOLIO}/enrollments/{{enrollment_id}}/requirements/1/review",
        body=lambda t: {"verdict": "COMPLETE"}),
    Row(PERSON, "POST", f"{PORTFOLIO}/enrollments/{{ready_id}}/certificate",
        body=lambda t: {"issued_date": _today()}),
    Row(PERSON, "POST", f"{LOGS}/{{log_id}}/decision", body=lambda t: {"status": "APPROVED"}),
    Row(PERSON, "POST", LOGS,
        body=lambda t: {"category": "SERVICE", "performed_on": _today(), "quantity": 1,
                        "description": "Visita al hogar", "user_ids": [t["user_id"]]}),
    # -- a row by its id -----------------------------------------------------------------------
    Row(ROW, "POST", f"{MEMBER}/xp", body=lambda t: {"category": "servicio", "points": 5},
        expected=NO_MEMBERSHIP),
    Row(ROW, "GET", MEETING, expected=NO_MEETING),
    Row(ROW, "PATCH", MEETING, body=lambda t: {"title": "Otra"}, expected=NO_MEETING),
    # Not found comes before «the whole club»: whose meeting it is stays unsaid (D3).
    Row(ROW, "PATCH", MEETING, body=lambda t: {"ministry": "adventurers"}, expected=NO_MEETING,
        # It has a list, passed by the direction of the club.
        director=(409, "meeting_has_attendance")),
    Row(ROW, "PUT", PLAN, body=lambda t: {"program_id": t["own_program_id"]}, expected=NO_MEETING,
        at={"unit_id": "own_unit_id"},
        # A meeting of pathfinders plans only its classes and its units (D9).
        director=(409, "unit_ministry_mismatch")),
    Row(ROW, "PUT", PLAN, body=lambda t: {"program_id": t["own_program_id"]}, expected=NO_UNIT,
        at={"meeting_id": "own_meeting_id"}, director=(409, "unit_ministry_mismatch")),
    Row(ROW, "DELETE", PLAN, expected=NO_MEETING),
    Row(ROW, "DELETE", PLAN, expected=NO_UNIT, at={"meeting_id": "own_meeting_id"}),
    Row(ROW, "POST", f"{MEETING}/plan",
        body=lambda t: {"unit_id": None, "kind": "NOTE", "note": "Ajena"}, expected=NO_MEETING),
    Row(ROW, "PATCH", ITEM, body=lambda t: {"note": "Ajena"}, expected=NO_MEETING),
    # Of a note: nothing to sign, whoever asks.
    Row(ROW, "GET", f"{ITEM}/candidates", expected=NO_MEETING,
        director=(422, "plan_item_not_signable")),
    Row(ROW, "POST", f"{ITEM}/sign", body=lambda t: {}, expected=NO_MEETING,
        director=(422, "plan_item_not_signable")),
    Row(ROW, "DELETE", ITEM, expected=NO_MEETING),
    Row(ROW, "PUT", f"{MEETING}/attendance", body=_entries("membership_id"), expected=NO_MEETING),
    Row(ROW, "PUT", f"{MEETING}/attendance", body=_entries("own_membership_id"),
        expected=NO_MEETING,
        # The list of a meeting is its ministry's, whoever passes it (D9).
        director=NO_MEMBERSHIP),
    Row(ROW, "PUT", f"{MEETING}/sheet", body=_entries("membership_id", marks=[]),
        expected=NO_MEETING),
    Row(ROW, "POST", f"{MEETING}/repeat",
        body=lambda t: {"until": (utcnow().date() + timedelta(days=7)).isoformat()},
        expected=NO_MEETING),
    Row(ROW, "POST", f"{CLASS}/enroll", body=lambda t: {"membership_ids": [t["membership_id"]]},
        expected=NO_MEMBERSHIP),
    Row(ROW, "POST", f"{CLASS}/enroll", body=lambda t: {"unit_id": t["unit_id"]}, expected=NO_UNIT),
    Row(ROW, "GET", f"{CLASS}/matrix", params=lambda t: {"unit_id": t["unit_id"]},
        expected=NO_UNIT),
    Row(ROW, "POST", f"{CLUB}/officers",
        body=lambda t: {"membership_id": t["membership_id"], "title": "CAPELLAN"},
        expected=NO_MEMBERSHIP),
    Row(ROW, "PATCH", OFFICER, body=lambda t: {"until": "2099-01-01"}, expected=NO_OFFICER),
    Row(ROW, "DELETE", OFFICER, expected=NO_OFFICER),
    Row(ROW, "PATCH", UNIT, body=lambda t: {"name": "Otro nombre"}, expected=NO_UNIT),
    Row(ROW, "PUT", f"{UNIT}/counselor", body=lambda t: {"membership_id": t["staff_id"]},
        expected=NO_UNIT),
    Row(ROW, "PUT", f"{UNIT}/counselor", body=lambda t: {"membership_id": t["staff_id"]},
        at={"unit_id": "own_unit_id"}, expected=NO_MEMBERSHIP,
        director=(409, "unit_ministry_mismatch")),
    Row(ROW, "DELETE", UNIT, expected=NO_UNIT),
    Row(ROW, "PUT", f"{MEMBER}/unit", body=lambda t: {"unit_id": None}, expected=NO_MEMBERSHIP),
    # A unit named in a body answers 400 in this route, as one of another club does.
    Row(ROW, "PUT", f"{MEMBER}/unit", body=lambda t: {"unit_id": t["unit_id"]},
        at={"membership_id": "own_membership_id"}, expected=UNIT_ELSEWHERE,
        director=(409, "unit_ministry_mismatch")),
    Row(ROW, "POST", f"{CLUB}/invitations", body=lambda t: {"unit_id": t["unit_id"]},
        expected=UNIT_ELSEWHERE, director=(409, "unit_ministry_mismatch")),
    Row(ROW, "POST", f"{INVITATION}/renew", expected=NO_INVITATION),
    Row(ROW, "DELETE", INVITATION, expected=NO_INVITATION),
    *(
        Row(ROW, method, route, at={"invitation_id": key}, expected=NO_INVITATION)
        for key in ("staff_link_id", "direction_link_id")
        for method, route in (("POST", f"{INVITATION}/renew"), ("DELETE", INVITATION))
    ),
    *(
        Row(ROW, "POST", f"{REQUEST}/{act}", body=lambda t: {}, expected=NO_MEMBERSHIP,
            at={"membership_id": "request_id"})
        for act in ("approve", "reject")
    ),
    Row(ROW, "PATCH", MEMBER, body=lambda t: {"role": "COUNSELOR"}, expected=NO_MEMBERSHIP),
    # The direction of another ministry is a row of it like any other.
    Row(ROW, "PATCH", MEMBER, body=lambda t: {"role": "INSTRUCTOR"},
        at={"membership_id": "staff_id"}, expected=NO_MEMBERSHIP),
    # -- bulk writes ---------------------------------------------------------------------------
    Row(BULK, "POST", f"{CLUB}/requests/approve-all", expected=lambda t: {"approved": 1}),
    Row(BULK, "PUT", f"{MEETING}/attendance", body=_entries("membership_id"),
        at={"meeting_id": "own_meeting_id"}, expected=lambda t: {"detail": NO_MEMBERSHIP[1]},
        director=NO_MEMBERSHIP),
    Row(BULK, "PUT", f"{MEETING}/sheet", body=_entries("membership_id", marks=[]),
        at={"meeting_id": "own_meeting_id"},
        expected=lambda t: {
            "conflicts": [],
            "rejected": [{"membership_id": t["membership_id"], "reason": "not_found"}],
        }),
    Row(BULK, "POST", f"{CLASS}/sign",
        body=lambda t: {"entries": [{"enrollment_id": t["class_enrollment_id"],
                                     "requirement_id": t["requirement_id"]}]},
        expected=lambda t: {"signed": 0, "skipped": [
            {"enrollment_id": t["class_enrollment_id"], "requirement_id": t["requirement_id"],
             "reason": "not_found"}]}),
    Row(BULK, "POST", f"{CLASS}/invest",
        body=lambda t: {"enrollment_ids": [t["class_enrollment_id"]]},
        expected=lambda t: {"invested": [], "skipped": [
            {"enrollment_id": t["class_enrollment_id"], "reason": "not_found"}]}),
    # «Everybody» is the ministry's: nobody was enrolled in this one.
    Row(BULK, "POST", f"{CLASS}/enroll", body=lambda t: {}, at={"program_id": "idle_program_id"},
        expected=lambda t: {"skipped": []}),
    # -- the whole club ------------------------------------------------------------------------
    Row(WHOLE, "PATCH", UNIT, body=lambda t: {"ministry": "adventurers"}),
    Row(WHOLE, "PATCH", UNIT, body=lambda t: {"ministry": "pathfinders"},
        at={"unit_id": "own_unit_id"}),
    Row(WHOLE, "PATCH", MEETING, body=lambda t: {"ministry": "pathfinders"},
        at={"meeting_id": "own_meeting_id"}),
    Row(WHOLE, "POST", f"{CLUB}/invitations", body=lambda t: {"ministry": "pathfinders"}),
    Row(WHOLE, "POST", f"{CLUB}/units",
        body=lambda t: {"name": "Ajena", "ministry": "pathfinders"}),
    Row(WHOLE, "POST", f"{CLUB}/meetings",
        body=lambda t: {"held_on": _today(), "title": "Ajena", "ministry": "pathfinders"}),
    Row(WHOLE, "PATCH", f"{CLUB}/profile", body=lambda t: {"meeting_day": "Domingo"}),
    Row(WHOLE, "PUT", f"{CLUB}/sheet-settings", body=lambda t: SHEET),
    Row(WHOLE, "PATCH", f"{CLUB}/brand", body=lambda t: {"tagline": "Otro lema"}),
    Row(WHOLE, "GET", f"{CLUB}/sites"),
    Row(WHOLE, "POST", f"{MEDIA}/logo", files=_image),
    Row(WHOLE, "DELETE", f"{MEDIA}/logo"),
    Row(WHOLE, "POST", f"{MEDIA}/brand/{{kind}}", files=_image),
    Row(WHOLE, "DELETE", f"{MEDIA}/brand/{{kind}}"),
    Row(WHOLE, "PUT", f"{NODE}/location",
        body=lambda t: {"latitude": 19.4, "longitude": -99.1}),
    Row(WHOLE, "PUT", f"{NODE}/placement-proposal", body=lambda t: {"church_name": "Otra iglesia"}),
    Row(WHOLE, "PATCH", f"{MEMBER}/ministry", body=lambda t: {"ministry": "adventurers"}),
    # The last one on a meeting: with a list, nobody deletes it.
    Row(ROW, "DELETE", MEETING, expected=NO_MEETING, director=(409, "meeting_has_attendance")),
    # -- and out of the club -------------------------------------------------------------------
    Row(ROW, "POST", f"{MEMBER}/remove", body=lambda t: {"reason": "Se mudó de ciudad"},
        expected=NO_MEMBERSHIP),
    Row(ROW, "POST", f"{MEMBER}/remove", body=lambda t: {"reason": "Se mudó de ciudad"},
        at={"membership_id": "staff_id"}, expected=NO_MEMBERSHIP),
]

# Routes under a club with no row of another ministry to protect.
NOT_STAFF = {
    ("GET", f"{CLUB}/profile"): "the club's page, the same for any signed-in account",
    ("GET", f"{CLUB}/brand"): "the brand is the whole club's, and every member reads it",
    ("GET", f"{CLUB}/sheet-settings"): "one setting per club, which every staff member reads",
    ("POST", f"{CLUB}/sites"): "only MASTER_GC adds a domain; no director does",
    ("POST", f"{NODE}/place"): "the administration places a club in the tree; no director does",
}


# ----------------------------------------------------------------------------
# Two clubs with a row of every kind
# ----------------------------------------------------------------------------
async def _ok(client, actor: dict, method: str, url: str, body: dict | None = None):
    response = await client.request(method, url, json=body, headers=actor["headers"])
    assert response.status_code in (200, 201), (method, url, response.text)
    return response.json()


async def _asks(factory, label: str, club_id: str, ministry: str | None) -> dict:
    """An adult whose request to join `club_id`, in `ministry`, waits."""
    person = await verified(factory, label)
    membership_id = uuid.uuid4()
    await execute(
        "INSERT INTO club_memberships (id, user_id, club_id, role, status, source, ministry_id)"
        " VALUES (:id, :u, :c, 'STUDENT', 'PENDING_APPROVAL', 'REQUEST',"
        " (SELECT id FROM ministries WHERE slug = :m))",
        id=membership_id, u=uuid.UUID(person["id"]), c=uuid.UUID(club_id), m=ministry,
    )
    return {**person, "membership_id": str(membership_id)}


async def _course(factory, label: str) -> dict:
    """A published course with an exam, of an instructor who is a stranger to both clubs."""
    honor = await _honor(factory, f"{label}-course", (True,))
    organizer = await factory.org(f"{label}-course-org", "association")
    instructor = await factory.user(f"{label}-course-teacher", "INSTRUCTOR", organizer["id"])
    course_id = uuid.uuid4()
    await execute(
        "INSERT INTO courses (id, honor_id, instructor_id, org_scope_id, title, status)"
        " VALUES (:id, :honor, :instructor, :org, :title, 'PUBLISHED')",
        id=course_id, honor=uuid.UUID(honor["id"]), instructor=uuid.UUID(instructor["id"]),
        org=uuid.UUID(organizer["id"]), title=factory.name(f"{label}-course"),
    )
    return {"id": course_id, "honor_id": uuid.UUID(honor["id"])}


async def _sits_the_exam(person: dict, club_id: str, course: dict) -> dict:
    """`person` takes the course and has failed its exam once: the ids of both."""
    enrollment_id, attempt_id = uuid.uuid4(), uuid.uuid4()
    await execute(
        "INSERT INTO honor_enrollments (id, user_id, honor_id, mode, club_id, course_id)"
        " VALUES (:id, :u, :honor, 'COURSE', :club, :course)",
        id=enrollment_id, u=uuid.UUID(person["id"]), honor=course["honor_id"],
        club=uuid.UUID(club_id), course=course["id"],
    )
    await execute(
        "INSERT INTO exam_attempts (id, enrollment_id, course_id, user_id, attempt_no, status,"
        " deadline_at, finished_at, passing_score, score_percent)"
        " VALUES (:id, :e, :course, :u, 1, 'FAILED', now(), now(), 80, 40)",
        id=attempt_id, e=enrollment_id, course=course["id"], u=uuid.UUID(person["id"]),
    )
    return {"exam_enrollment_id": str(enrollment_id), "attempt_id": str(attempt_id)}


async def _rows_of(client, factory, label: str, club_id: str, director: dict, person: dict,
                   unit_id: str, ministry: str, program: dict, course: dict) -> dict:
    """One row of `ministry` of every kind in `club_id`, made by its `director` around `person`,
    a member of the unit `unit_id`: the ids the routes take."""
    base = f"{API}/clubs/{club_id}"
    club = {"id": club_id}
    leader = await staff(factory, f"{label}-dir", club, "CLUB_DIRECTOR", ministry)
    asker = await _asks(factory, f"{label}-ask", club_id, ministry)

    async def invite(**body) -> str:
        made = await _ok(client, director, "POST", f"{base}/invitations",
                         {"ministry": ministry, **body})
        return made["invitation"]["id"]

    meeting = await _ok(client, director, "POST", f"{base}/meetings", {
        "held_on": _today(), "title": factory.name(f"{label}-meeting"), "ministry": ministry})
    await _ok(client, director, "PUT", f"{base}/meetings/{meeting['id']}/attendance",
              {"entries": [{"membership_id": person["membership_id"], "status": "PRESENT"}]})
    plan_item_id = uuid.uuid4()
    await execute(
        "INSERT INTO club_meeting_plan_items (id, meeting_id, kind, note)"
        " VALUES (:id, :m, 'NOTE', 'Traer cuerda')",
        id=plan_item_id, m=uuid.UUID(meeting["id"]),
    )
    officer = await _ok(client, director, "POST", f"{base}/officers", {
        "membership_id": person["membership_id"], "title": "OTRO",
        "custom_title": factory.name(f"{label}-cargo")})
    await _ok(client, director, "POST", f"{base}/members/{person['membership_id']}/xp",
              {"category": "servicio", "points": 5})
    enrolled = await _ok(client, director, "POST", f"{base}/classes/{program['id']}/enroll",
                         {"membership_ids": [person["membership_id"]]})
    # Of the hours that count: the ones `_furnish` leaves still wait for a decision.
    await execute(
        "INSERT INTO activity_logs (id, user_id, club_id, category, performed_on, quantity,"
        " description, status, decided_at)"
        " VALUES (gen_random_uuid(), :u, :c, 'SERVICE', :on, 3, 'Limpieza', 'APPROVED', now())",
        u=uuid.UUID(person["id"]), c=uuid.UUID(club_id), on=date.fromisoformat(_today()),
    )
    return {
        "user_id": person["id"],
        "handle": person["handle"],
        "membership_id": person["membership_id"],
        "staff_id": leader["membership_id"],
        "staff_user_id": leader["id"],
        "request_id": asker["membership_id"],
        "asker_id": asker["id"],
        "unit_id": unit_id,
        "meeting_id": meeting["id"],
        "plan_item_id": str(plan_item_id),
        "officer_id": officer["id"],
        "invitation_id": await invite(max_uses=5),
        "staff_link_id": await invite(role="COUNSELOR", email=factory.email(f"{label}-staff")),
        "direction_link_id": await invite(
            role="CLUB_DIRECTOR", email=factory.email(f"{label}-direction")),
        "enrollment_id": person["enrollment"],
        "ready_id": person["ready"],
        "evidence_id": person["evidence"],
        "log_id": person["log"],
        "class_enrollment_id": enrolled["enrolled"][0]["enrollment_id"],
        **await _sits_the_exam(person, club_id, course),
    }


async def _sweep_world(client, factory, label: str) -> dict:
    """`world`, and three targets: `p` (pathfinders), `x` (its twin in another club) and `a`
    (adventurers). Every target asks its ids of the SAME club, that of the caller. Of the whole
    club, without ministry: `n1`, `u0`, the request `n_ask` and the meeting `m0`."""
    association = await factory.org(f"{label}-assoc", "association")
    w = await world(factory, label, association)
    other = await fetch_one(
        "SELECT m.club_id, d.user_id FROM club_memberships m JOIN club_memberships d"
        " ON d.club_id = m.club_id AND d.role = 'CLUB_DIRECTOR' WHERE m.id = :id",
        id=uuid.UUID(w["x1"]["membership_id"]),
    )
    other_id = str(other["club_id"])
    other_director = {"id": str(other["user_id"]), "headers": auth_headers(other["user_id"])}
    ux = await unit(factory, f"{label}-ux", {"id": other_id}, "adventurers")
    await into_unit(w["x1"], ux)
    await _furnish(client, factory, w, label, ("a1", "p1", "n1", "x1"))

    club_id = w["club"]["id"]
    program = await _program(factory, f"{label}-class", ministry="adventurers")
    idle = await _program(factory, f"{label}-idle", ministry="adventurers")
    theirs = await _program(factory, f"{label}-theirs", ministry="pathfinders")
    course = await _course(factory, label)
    director = w["director"]
    a = await _rows_of(client, factory, f"{label}-adv", club_id, director, w["a1"], w["ua"],
                       "adventurers", program, course)
    p = await _rows_of(client, factory, f"{label}-pat", club_id, director, w["p1"], w["up"],
                       "pathfinders", program, course)
    x = await _rows_of(client, factory, f"{label}-out", other_id, other_director, w["x1"], ux,
                       "adventurers", program, course)
    base = f"{API}/clubs/{club_id}"
    await _ok(client, director, "PUT", f"{base}/meetings/{p['meeting_id']}/units/{w['up']}/plan",
              {"program_id": theirs["id"]})
    await _ok(client, director, "POST", f"{base}/classes/{theirs['id']}/enroll",
              {"membership_ids": [w["p1"]["membership_id"]]})
    m0 = await _ok(client, director, "POST", f"{base}/meetings",
                   {"held_on": _today(), "title": factory.name(f"{label}-m0")})
    n_ask = await _asks(factory, f"{label}-none-ask", club_id, None)
    # Ready to be invested: it is the reach, not the state of the card, that stops them.
    for target in (p, x):
        await execute(
            "UPDATE honor_enrollments SET status = 'READY', ready_at = now() WHERE id = :e",
            e=uuid.UUID(target["class_enrollment_id"]),
        )

    shared = {
        "club_id": club_id,
        "kind": "icon",
        "program_id": program["id"],
        "requirement_id": program["requirements"][0],
        "idle_program_id": idle["id"],
        "own_program_id": program["id"],
        "own_unit_id": w["ua"],
        "own_meeting_id": a["meeting_id"],
        "own_membership_id": w["a1"]["membership_id"],
    }
    # What a list must not carry: every id of the other ministry, and its names.
    people = [p["user_id"], p["staff_user_id"], p["asker_id"], w["n1"]["id"], n_ask["id"]]
    units = [w["up"], w["u0"]]
    names = [
        row["name"]
        for table, ids in (("users", people), ("club_units", units))
        for row in await fetch_all(
            f"SELECT name FROM {table} WHERE id = ANY(:ids)", ids=[uuid.UUID(i) for i in ids]
        )
    ]
    assert len(names) == len(people) + len(units)
    foreign = {
        *p.values(), *people, *units, *names, w["n1"]["membership_id"], w["n1"]["handle"],
        w["n1"]["enrollment"], w["n1"]["ready"], w["n1"]["log"], n_ask["membership_id"], m0["id"],
        theirs["id"], factory.name(f"{label}-pat-cargo"), factory.name(f"{label}-pat-meeting"),
        factory.name(f"{label}-m0"),
    }
    mine = {*a.values(), program["id"], factory.name(f"{label}-a1"), factory.name(f"{label}-ua")}
    assert not mine & foreign
    return {**w, "p": {**p, **shared}, "x": {**x, **shared}, "foreign": foreign, "mine": mine}


def _answer(response) -> tuple:
    try:
        body = response.json()
    except json.JSONDecodeError:
        body = response.text
    return response.status_code, body


def _anywhere(response, tokens: set[str]) -> set[str]:
    """The tokens the body carries. Bytes decoded, not the JSON text, which may escape."""
    status, body = _answer(response)
    text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
    return {token for token in tokens if token in text}


# Everything of the club that is not of adventurers, row by row.
_SNAPSHOT = {
    "club_memberships": "t.club_id = :club AND t.ministry_id IS DISTINCT FROM :ministry",
    "club_units": "t.club_id = :club AND t.ministry_id IS DISTINCT FROM :ministry",
    "club_invitations": "t.club_id = :club AND t.ministry_id IS DISTINCT FROM :ministry",
    "club_meetings": "t.club_id = :club AND t.ministry_id IS DISTINCT FROM :ministry",
    "club_meeting_plan_items": "t.meeting_id IN (SELECT id FROM club_meetings WHERE"
                               " club_id = :club AND ministry_id IS DISTINCT FROM :ministry)",
    "club_attendance": "t.membership_id IN (SELECT id FROM club_memberships WHERE club_id = :club"
                       " AND ministry_id IS DISTINCT FROM :ministry)",
    "club_officers": "t.membership_id IN (SELECT id FROM club_memberships WHERE club_id = :club"
                     " AND ministry_id IS DISTINCT FROM :ministry)",
    "xp_awards": "t.user_id = ANY(:people)",
    "activity_logs": "t.user_id = ANY(:people)",
    "honor_enrollments": "t.user_id = ANY(:people)",
    "requirement_progress": "t.enrollment_id IN"
                            " (SELECT id FROM honor_enrollments WHERE user_id = ANY(:people))",
    "certificates": "t.user_id = ANY(:people)",
    "users": "t.id = ANY(:people)",
    "organizations": "t.id = :club",
    "club_brands": "t.club_id = :club",
    "club_sheet_settings": "t.club_id = :club",
}


async def _snapshot(w: dict) -> dict[str, list[str]]:
    ministry = await fetch_one("SELECT id FROM ministries WHERE slug = 'adventurers'")
    club = uuid.UUID(w["club"]["id"])
    people = [
        row["user_id"]
        for row in await fetch_all(
            "SELECT user_id FROM club_memberships WHERE club_id = :club"
            " AND ministry_id IS DISTINCT FROM :ministry",
            club=club, ministry=ministry["id"],
        )
    ]
    values = {"club": club, "ministry": ministry["id"], "people": people}
    return {
        table: [
            row["line"]
            for row in await fetch_all(
                f"SELECT t::text AS line FROM {table} t WHERE {where} ORDER BY 1",
                **{key: value for key, value in values.items() if f":{key}" in where},
            )
        ]
        for table, where in _SNAPSHOT.items()
    }


# ----------------------------------------------------------------------------
# The sweep
# ----------------------------------------------------------------------------
def _report(misses: dict[str, object]) -> str:
    """Every miss, one per line: pytest cuts a long dictionary."""
    return "\n" + "\n".join(f"{where}: {why}" for where, why in misses.items())


async def _miss(client, w: dict, row: Row) -> str | None:
    """Why this row lets something of another ministry through, or None."""
    response = await row.call(client, w["dir_a"], w["p"])
    status, body = _answer(response)
    if row.kind == ROW:
        expected = (row.expected[0], {"detail": row.expected[1]})
        if (status, body) != expected:
            return f"{(status, body)}, not {expected}"
        twin = _answer(await row.call(client, w["dir_a"], w["x"]))
        return None if twin == expected else f"another club's answers {twin}"
    if row.kind == PERSON:
        twin = _answer(await row.call(client, w["dir_a"], w["x"]))
        if status < 400 or (status, body) != twin:
            return f"{(status, body)}, and another club's {twin}"
        return None
    if row.kind == WHOLE:
        return None if (status, body) == (403, {"detail": CLUB_WIDE_ONLY}) else f"{(status, body)}"
    if row.kind == BULK:
        expected = row.expected(w["p"])
        if status not in (200, 404) or {key: body.get(key) for key in expected} != expected:
            return f"{(status, body)}, without {expected}"
        # What the caller sent comes back; nothing else of theirs does.
        leaked = _anywhere(response, w["foreign"]) - set(re.findall(r"[\w-]{36}", str(expected)))
        return f"names {leaked}" if leaked else None
    if status != 200:
        return f"{(status, body)}"
    if leaked := _anywhere(response, w["foreign"]):
        return f"names {leaked}"
    # A list that is empty for another reason proves nothing.
    return None if row.empty or _anywhere(response, w["mine"]) else "does not name their own"


@requires_db
async def test_a_ministry_direction_never_crosses(client, factory, r2, private_r2, mails):  # noqa: F811
    w = await _sweep_world(client, factory, "cross")
    before = await _snapshot(w)
    assert all(before[table] for table in before if table not in (
        "certificates", "club_brands", "club_sheet_settings"))
    misses = {}
    for number, row in enumerate(TABLE):
        miss = await _miss(client, w, row)
        if miss is not None:
            misses[f"{number}. {row}"] = miss
    after = await _snapshot(w)
    misses.update({table: "changed" for table in before if before[table] != after[table]})
    assert not misses, _report(misses)


@requires_db
async def test_the_club_direction_crosses_freely(client, factory, r2, private_r2, mails):  # noqa: F811
    w = await _sweep_world(client, factory, "free")
    misses = {}
    for number, row in enumerate(TABLE):
        response = await row.call(client, w["director"], w["p"])
        status, body = _answer(response)
        detail = body.get("detail") if isinstance(body, dict) else None
        if row.director is not None:
            wrong = (status, detail) != row.director
        elif row.kind == LIST:
            # Alive: what the sweep must not find there is there to be found.
            wrong = status != 200 or not _anywhere(response, w["foreign"])
        elif row.kind == PERSON:
            wrong = status >= 400
        else:
            wrong = status == 404 or detail == CLUB_WIDE_ONLY
        if wrong:
            misses[f"{number}. {row}"] = (status, body)
    assert not misses, _report(misses)


def _club_routes() -> set[tuple[str, str]]:
    return {
        (method, route.path)
        for route in app.routes
        if "/clubs/{" in getattr(route, "path", "")
        for method in route.methods - {"HEAD", "OPTIONS"}
    }


def test_the_sweep_names_every_club_route():
    swept = {(row.method, row.route) for row in TABLE if "/clubs/{" in row.route}
    routes = _club_routes()
    assert ("GET", f"{CLUB}/members") in routes
    assert routes - swept - set(NOT_STAFF) == set(), "place it in TABLE, or in NOT_STAFF"
    assert (swept | set(NOT_STAFF)) - routes == set(), "no such route"
    assert swept & set(NOT_STAFF) == set()
    assert all(NOT_STAFF.values())
