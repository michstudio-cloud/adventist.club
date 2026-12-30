"""Migration 041: who named a director, the club or the administration."""
import uuid
from pathlib import Path

from sqlalchemy import text

from app.models import User
from tests.conftest import SessionLocal, module_factory, requires_db
from tests.test_ministry_reach_schema import _statements, rejected, run

pytestmark = requires_db

factory = module_factory("viaschema")

MIGRATION = Path(__file__).resolve().parents[1] / "migrations" / "041_club_approval_via.sql"

SET_VIA = "UPDATE users SET club_approval_via = :via WHERE id = :id"


async def test_the_migration_is_idempotent_and_fills_no_row(factory):
    person = await factory.user("existing", "CLUB_DIRECTOR")
    for _ in range(2):
        async with SessionLocal() as db:
            for statement in _statements(MIGRATION.read_text()):
                await db.execute(text(statement))
            await db.commit()
    async with SessionLocal() as db:
        assert (await db.get(User, uuid.UUID(person["id"]))).club_approval_via is None


async def test_only_the_club_is_written_down(factory):
    person = uuid.UUID((await factory.user("via", "CLUB_DIRECTOR"))["id"])
    for via in ("club", None):
        await run(SET_VIA, via=via, id=person)
    for via in ("admin", "CLUB", ""):
        await rejected("users_club_approval_via_ck", SET_VIA, via=via, id=person)
