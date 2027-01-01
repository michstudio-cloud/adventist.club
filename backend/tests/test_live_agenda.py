"""Agenda del club — the live notice (D9): who hears that the agenda of a club changed, and when."""
import uuid
from datetime import timedelta

from sqlalchemy import text

from app.config import settings
from app.db import SessionLocal
from app.security import utcnow
from app.services import live
from tests.agenda_helpers import agenda_world
from tests.conftest import module_factory, requires_db
from tests.folder_helpers import enroll_class
from tests.join_helpers import execute
from tests.test_live import PING, _all_topics, listening
from tests.test_portfolio import _submit

factory = module_factory("liveagenda")


async def _agendas(person) -> set[str]:
    """The agendas `person` hears of."""
    return {topic for topic in await _all_topics(person) if topic.startswith("agenda:")}


@requires_db
async def test_the_agenda_is_told_once_and_only_on_commit(client, factory):
    w = await agenda_world(factory, "staged")
    club = uuid.UUID(w["club"]["id"])
    async with listening(w, "a1", "x1") as subs, SessionLocal() as db:
        await db.execute(text("SELECT 1"))
        live.stage_agenda(db, club)
        live.stage_agenda(db, club)
        await db.rollback()
        await db.execute(text("SELECT 1"))
        await db.commit()
        assert subs["a1"].take() == []  # forgotten with the rollback
        async with db.begin_nested():
            live.stage_agenda(db, club)
            live.stage_agenda(db, club)
        assert subs["a1"].take() == []  # a savepoint is not a commit
        await db.commit()
        assert subs["a1"].take() == [{"kind": "agenda", "id": str(club)}]
        assert subs["x1"].take() == []
        await db.execute(text("SELECT 1"))
        await db.commit()
        assert subs["a1"].take() == []  # told once


@requires_db
async def test_who_hears_the_agenda_of_a_club(client, factory):
    w = await agenda_world(factory, "who")
    club = f"agenda:{w['club']['id']}"
    for key in ("a1", "a2", "p1", "n1", "cou_a", "cou_p", "ins_a", "sec_a", "dir_a", "director",
                "guardian"):
        assert await _agendas(w[key]) == {club}, key
    for key in ("waiting", "admin"):
        assert await _agendas(w[key]) == set(), key
    assert await _agendas(w["x1"]) == {f"agenda:{w['other_club_id']}"}


async def test_the_change_is_written_as_the_contract_says():
    broker, club = live.Broker(), uuid.uuid4()
    sub = broker.subscribe(uuid.uuid4(), frozenset({"agenda:c"}))
    stream = live.events(sub)
    assert await anext(stream) == PING
    broker.publish({live.agenda_topic("c")}, live.AGENDA, club)
    assert await anext(stream) == (
        f'event: change\ndata: {{"kind":"agenda","id":"{club}"}}\n\n').encode()
    await stream.aclose()


@requires_db
async def test_the_agenda_needs_no_church_letter(client, factory, monkeypatch):
    w = await agenda_world(factory, "letter")
    monkeypatch.setattr(
        settings, "LEADER_VERIFICATION_ENFORCED_FROM", utcnow().date() - timedelta(days=1)
    )
    assert await _all_topics(w["cou_a"]) == {
        f"user:{w['cou_a']['id']}", f"agenda:{w['club']['id']}"}


@requires_db
async def test_a_withdrawn_consent_stops_the_agenda(client, factory):
    w = await agenda_world(factory, "consent")
    own, child = f"user:{w['guardian']['id']}", f"user:{w['a1']['id']}"
    everything = {own, child, f"agenda:{w['club']['id']}"}
    guardian, a1 = uuid.UUID(w["guardian"]["id"]), uuid.UUID(w["a1"]["id"])

    async def consent(status):
        await execute("UPDATE guardianships SET consent_status = :s WHERE guardian_id = :g",
                      s=status, g=guardian)

    assert await _all_topics(w["guardian"]) == everything
    await consent("REJECTED")
    assert await _all_topics(w["guardian"]) == {own}
    await consent("APPROVED")
    assert await _all_topics(w["guardian"]) == everything
    await execute("UPDATE users SET is_minor = false, birth_date = :b WHERE id = :u",
                  b=utcnow().date() - timedelta(days=20 * 366), u=a1)
    assert await _all_topics(w["guardian"]) == {own}


@requires_db
async def test_whoever_left_the_club_hears_nothing(client, factory):
    w = await agenda_world(factory, "left")
    await execute("UPDATE club_memberships SET status = 'ENDED' WHERE id = :m",
                  m=uuid.UUID(w["a2"]["membership_id"]))
    await execute("UPDATE users SET organization_id = NULL WHERE id = :u",
                  u=uuid.UUID(w["a2"]["id"]))
    assert await _all_topics(w["a2"]) == {f"user:{w['a2']['id']}"}


@requires_db
async def test_an_enrollment_is_still_told(client, factory):
    w = await agenda_world(factory, "enrollment")
    card = await enroll_class(client, w["a1"], w["program"])
    async with listening(w, "a1") as subs:
        assert (await _submit(client, w["a1"], card["id"], 1)).status_code == 200
        assert subs["a1"].take() == [{"kind": "enrollment", "id": card["id"]}]
