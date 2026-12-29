"""Migration 039: the surface of a club site and the rules the database enforces on it."""

from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.models import ClubSite
from tests.conftest import SessionLocal, fetch_one, module_factory, requires_db

pytestmark = requires_db

factory = module_factory("sitesurface")

MIGRATION = Path(__file__).resolve().parents[1] / "migrations" / "039_club_site_surface.sql"

INSERT_SITE = (
    "INSERT INTO club_sites (club_id, host, kind, status, is_primary, surface)"
    " VALUES (:club, :host, :kind, :status, :primary, :surface)"
)


def _statements(sql: str) -> list[str]:
    """The file split on `;`, so no statement (nor a string literal in one) may hold one."""
    body = "\n".join(line for line in sql.splitlines() if not line.lstrip().startswith("--"))
    return [statement.strip() for statement in body.split(";") if statement.strip()]


async def run(sql: str, **params) -> None:
    """One statement in its own transaction."""
    async with SessionLocal() as db:
        await db.execute(text(sql), params)
        await db.commit()


async def rejected(constraint: str, sql: str, **params) -> None:
    """The statement must fail, and because of that constraint, not of something else."""
    with pytest.raises(IntegrityError, match=f'"{constraint}"'):
        await run(sql, **params)


async def new_club(factory, label: str) -> str:
    return (await factory.org(label, "club"))["id"]


def site(
    club: str,
    host: str,
    surface: str = "door",
    kind: str = "custom",
    status: str = "pending",
    primary: bool = False,
) -> dict:
    return {
        "club": club,
        "host": host,
        "surface": surface,
        "kind": kind,
        "status": status,
        "primary": primary,
    }


async def test_the_migration_is_idempotent():
    for _ in range(2):
        async with SessionLocal() as db:
            for statement in _statements(MIGRATION.read_text()):
                await db.execute(text(statement))
            await db.commit()


async def test_existing_rows_are_doors(factory):
    club = await new_club(factory, "old-row")
    host = f"old.{factory.prefix}.example"
    await run(
        "INSERT INTO club_sites (club_id, host, kind) VALUES (:club, :host, 'custom')",
        club=club,
        host=host,
    )

    row = await fetch_one("SELECT id FROM club_sites WHERE host = :host", host=host)
    async with SessionLocal() as db:
        stored = await db.get(ClubSite, row["id"])
    assert stored.surface == "door"


async def test_the_surface_is_a_closed_list(factory):
    club = await new_club(factory, "closed-list")
    host = f"list.{factory.prefix}.example"

    await rejected("club_sites_surface_ck", INSERT_SITE, **site(club, host, surface="panel"))
    for surface in ("door", "admin", "dash"):
        await run(INSERT_SITE, **site(club, f"{surface}.{host}", surface=surface))


async def test_only_a_custom_site_is_a_space(factory):
    club = await new_club(factory, "custom-only")
    host = f"platform.{factory.prefix}.example"

    for surface in ("admin", "dash"):
        await rejected(
            "club_sites_surface_kind_ck",
            INSERT_SITE,
            **site(club, host, surface=surface, kind="platform"),
        )
    await run(INSERT_SITE, **site(club, host, kind="platform"))


async def test_the_primary_is_a_door(factory):
    club = await new_club(factory, "primary-door")
    host = f"primary.{factory.prefix}.example"

    await rejected(
        "club_sites_primary_door_ck",
        INSERT_SITE,
        **site(club, host, surface="dash", status="active", primary=True),
    )
    await run(INSERT_SITE, **site(club, host, status="active", primary=True))


async def test_one_active_space_of_each_kind(factory):
    club = await new_club(factory, "one-space")
    other = await new_club(factory, "other-space")
    host = f"space.{factory.prefix}.example"

    await run(INSERT_SITE, **site(club, f"admin.{host}", surface="admin", status="active"))
    await rejected(
        "club_sites_surface_key",
        INSERT_SITE,
        **site(club, f"admin2.{host}", surface="admin", status="active"),
    )
    # Only active spaces count, and doors are unlimited.
    await run(INSERT_SITE, **site(club, f"admin2.{host}", surface="admin"))
    await run(INSERT_SITE, **site(club, f"one.{host}", status="active"))
    await run(INSERT_SITE, **site(club, f"two.{host}", status="active"))
    # One of each kind, per club.
    await run(INSERT_SITE, **site(club, f"dash.{host}", surface="dash", status="active"))
    await run(INSERT_SITE, **site(other, f"other.{host}", surface="admin", status="active"))
