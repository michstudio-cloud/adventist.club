"""Migration 035: the club_brands and club_sites tables and the rules the database enforces."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.conftest import SessionLocal, fetch_one, module_factory, requires_db

pytestmark = requires_db

factory = module_factory("sitesschema")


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


async def test_tables_exist():
    row = await fetch_one(
        "SELECT to_regclass('public.club_brands')::text AS brands,"
        " to_regclass('public.club_sites')::text AS sites"
    )
    assert (row["brands"], row["sites"]) == ("club_brands", "club_sites")


async def test_brand_constraints(factory):
    club = await new_club(factory, "brand-a")
    other = await new_club(factory, "brand-b")
    slug = f"{factory.prefix}-a"
    insert = "INSERT INTO club_brands (club_id, slug) VALUES (:club, :slug)"

    for bad in ("Mahanaim", "ab", "-abc", "abc-", "with space"):
        await rejected("club_brands_slug_ck", insert, club=club, slug=bad)

    await run(insert, club=club, slug=slug)
    row = await fetch_one(
        "SELECT font, scheme, published, created_at, updated_at FROM club_brands"
        " WHERE club_id = :club",
        club=club,
    )
    assert (row["font"], row["scheme"], row["published"]) == ("geist", "auto", False)
    assert row["created_at"] is not None and row["updated_at"] is not None

    update = "UPDATE club_brands SET {} WHERE club_id = :club"
    await rejected("club_brands_color_ck", update.format("color = 'azul'"), club=club)
    await rejected("club_brands_accent_ck", update.format("accent = '#12345'"), club=club)
    await rejected("club_brands_scheme_ck", update.format("scheme = 'sepia'"), club=club)
    await rejected("club_brands_published_ck", update.format("published = true"), club=club)
    await run(
        update.format("color = '#1D4ED8', accent = '#f59e0b', scheme = 'dark', published = true"),
        club=club,
    )

    await rejected("club_brands_slug_key", insert, club=other, slug=slug)
    await rejected("club_brands_pkey", insert, club=club, slug=f"{factory.prefix}-b")


async def test_site_constraints(factory):
    club = await new_club(factory, "site-a")
    other = await new_club(factory, "site-b")
    host = f"{factory.prefix}.org"
    insert = (
        "INSERT INTO club_sites (club_id, host, kind, status, is_primary)"
        " VALUES (:club, :host, :kind, :status, :primary)"
    )

    def site(club_id=club, name=host, kind="custom", status="pending", primary=False) -> dict:
        return {"club": club_id, "host": name, "kind": kind, "status": status, "primary": primary}

    await rejected("club_sites_host_ck", insert, **site(name=f"Club.{host}"))
    await rejected("club_sites_kind_ck", insert, **site(kind="other"))
    await rejected("club_sites_status_ck", insert, **site(status="deleted"))
    await rejected("club_sites_primary_ck", insert, **site(primary=True))
    await rejected("club_sites_primary_ck", insert, **site(status="disabled", primary=True))

    # Only the required columns: the rest come from the defaults.
    await run(
        "INSERT INTO club_sites (club_id, host, kind) VALUES (:club, :host, 'custom')",
        club=club,
        host=host,
    )
    row = await fetch_one(
        "SELECT id, status, is_primary, created_at FROM club_sites WHERE host = :host", host=host
    )
    assert isinstance(row["id"], uuid.UUID)
    assert (row["status"], row["is_primary"]) == ("pending", False)
    assert row["created_at"] is not None

    await rejected("club_sites_host_key", insert, **site(club_id=other))

    await run(insert, **site(name=f"one.{host}", status="active", primary=True))
    await rejected(
        "club_sites_primary_key",
        insert,
        **site(name=f"two.{host}", kind="platform", status="active", primary=True),
    )
    # The primary index is per club, and it only counts primary rows.
    await run(insert, **site(name=f"two.{host}", kind="platform", status="active"))
    await run(insert, **site(club_id=other, name=f"three.{host}", status="active", primary=True))


async def test_rows_go_with_the_club(factory):
    club = await new_club(factory, "gone")
    editor = await factory.user("editor")
    host = f"gone.{factory.prefix}.org"
    await run(
        "INSERT INTO club_brands (club_id, slug, updated_by) VALUES (:club, :slug, :user)",
        club=club,
        slug=f"{factory.prefix}-gone",
        user=editor["id"],
    )
    await run(
        "INSERT INTO club_sites (club_id, host, kind, created_by, activated_by)"
        " VALUES (:club, :host, 'custom', :user, :user)",
        club=club,
        host=host,
        user=editor["id"],
    )

    await run("DELETE FROM users WHERE id = :user", user=editor["id"])
    brand = await fetch_one("SELECT updated_by FROM club_brands WHERE club_id = :club", club=club)
    assert brand["updated_by"] is None
    site = await fetch_one(
        "SELECT created_by, activated_by FROM club_sites WHERE club_id = :club", club=club
    )
    assert (site["created_by"], site["activated_by"]) == (None, None)

    await run("DELETE FROM organizations WHERE id = :club", club=club)
    left = await fetch_one(
        "SELECT (SELECT count(*) FROM club_brands WHERE club_id = :club) AS brands,"
        " (SELECT count(*) FROM club_sites WHERE club_id = :club) AS sites",
        club=club,
    )
    assert (left["brands"], left["sites"]) == (0, 0)
