"""Clases de la Interamericana · la base de datos: la carga en borrador, en su sitio, y lo que informa
(migrations/import_iad_curriculum.py).

The source is the invented one of tests/data/iad_curriculum. Each test loads it with a prefix of its own
(slugs, codes, names and the honors it looks up), which the conftest cleanup removes.
"""

import contextlib
import functools
import hashlib
import uuid
from dataclasses import replace

import psycopg
import pytest

from app.config import settings
from tests.conftest import DB_AVAILABLE, TEST_DATABASE_URL, module_factory, requires_db
from tests.iad_helpers import (
    BACKEND_DIR, FIXTURES, add_honor, built, connect, importer, load_drafts, program, seed_honors, snapshot,
)
from tests.test_activity import ENROLLMENTS, _certified_honor, _detail, _enroll_program

factory = module_factory("iad")


@pytest.fixture(scope="module", autouse=True)
def youth():
    """The ministry of Líder Juvenil, which a test database may lack. Autouse: it outlives `factory`, whose
    cleanup removes the programs that hang from it."""
    if not DB_AVAILABLE:
        yield
        return
    with connect() as conn:
        added = conn.execute("INSERT INTO ministries (slug, name, status) VALUES ('youth', 'Youth', 'active')"
                             " ON CONFLICT (slug) DO NOTHING RETURNING id").fetchone()
    yield
    if added:
        with connect() as conn:
            conn.execute("DELETE FROM ministries WHERE id = %s", added)


def _query(sql: str, *params) -> list[tuple]:
    with connect() as conn:
        return conn.execute(sql, params).fetchall()


def _execute(sql: str, *params) -> None:
    with connect() as conn:
        conn.execute(sql, params)


def _run(factory, prefix: str, programs: list) -> dict:
    with connect() as conn:
        return importer.run(conn, programs, prefix=prefix, operator=factory.email("importer"))


def _program_id(prefix: str, slug: str) -> uuid.UUID:
    return _query("SELECT id FROM programs WHERE slug = %s", f"{prefix}-{slug}")[0][0]


def _requirement(prefix: str, slug: str, label: str) -> tuple:
    """(kind, evidence_required, target_honor_id, target_program_id)"""
    [row] = _query("SELECT r.kind, r.evidence_required, r.target_honor_id, r.target_program_id"
                   " FROM program_requirements r JOIN programs p ON p.id = r.program_id"
                   " WHERE p.slug = %s AND r.label = %s", f"{prefix}-{slug}", label)
    return row


def _stamps(prefix: str) -> dict[str, tuple]:
    """When each program was last written, and how many audit rows it has."""
    return {slug: row for slug, *row in _query(
        "SELECT p.slug, p.updated_at, (SELECT count(*) FROM audit_log a WHERE a.entity_id = p.id::text)"
        " FROM programs p WHERE p.slug LIKE %s", f"{prefix}-%")}


def _actions(report: dict) -> dict[str, str]:
    return {p["slug"]: p["action"] for p in report["programs"]}


def _not_linked(report: dict, prefix: str) -> dict[tuple[str, str], tuple[list[str], str]]:
    return {(p["slug"].removeprefix(f"{prefix}-"), item["label"]): (item["honors"], item["reason"])
            for p in report["programs"] for item in p["honors_not_linked"]}


def _reworded(slugs: set[str]) -> list:
    """The invented source with one more word in every text of these programs."""
    return [p if p.spec.slug not in slugs else replace(p, sections=tuple(
        replace(s, requirements=tuple(replace(r, text=f"{r.text} Distinto.") for r in s.requirements))
        for s in p.sections)) for p in built()]


# ----------------------------------------------------------------------------
# What is written
# ----------------------------------------------------------------------------
@requires_db
async def test_it_creates_drafts_with_the_kinds_the_database_allows(factory):
    honor = seed_honors(f"{factory.prefix}-crea")
    prefix, report = load_drafts(factory, "crea")
    assert (report["created"], report["updated"], report["unchanged"], report["skipped_not_draft"]) == (16, 0, 0, [])
    assert set(_actions(report).values()) == {"created"}
    assert sum(p["requirements"] for p in report["programs"]) == 38
    assert sum(p["sections"] for p in report["programs"]) == 23
    kinds = {kind: sum(p["kinds"][kind] for p in report["programs"]) for kind in ("FREE", "HONOR", "PROGRAM")}
    assert kinds == {"FREE": 29, "HONOR": 2, "PROGRAM": 7}

    stored = _query(
        "SELECT p.slug, m.slug, p.status, p.version, p.authority, p.source, p.license, p.source_url, p.code, p.name,"
        " p.kind, p.sort_order, p.issuer_level, p.description FROM programs p JOIN ministries m ON m.id = p.ministry_id"
        " WHERE p.slug LIKE %s", f"{prefix}-%")
    assert sorted(stored) == sorted(
        (f"{prefix}-{p.spec.slug}", p.spec.ministry, "DRAFT", 1, "IAD", "mundoja.org",
         "© GC Youth Ministries, permiso pendiente", p.source_url, f"{prefix}-{p.spec.code}", f"{prefix} {p.spec.name}",
         p.spec.kind, p.spec.sort_order, p.spec.issuer_level, p.description) for p in built())

    assert _requirement(prefix, "amigo", "II.1") == ("HONOR", True, honor, None)
    assert _requirement(prefix, "guia-mayor", "I.3") == ("HONOR", True, honor, None)  # of another ministry
    assert _requirement(prefix, "amigo-de-la-naturaleza", "Base") == (
        "PROGRAM", True, None, _program_id(prefix, "amigo"))
    assert _requirement(prefix, "guia-mayor-avanzado", "1.2") == (
        "PROGRAM", True, None, _program_id(prefix, "guia-mayor"))
    # what the source calls HOURS, or PROGRAM without saying which, anyone can sign
    source_kinds = {(p.spec.slug, r.label): (r.app_kind, r.program_slug) for p in built() for r in p.requirements}
    assert source_kinds["amigo", "III.1"] == ("HOURS", None)
    assert source_kinds["guia-mayor-instructor", "1.2"] == ("PROGRAM", None)
    assert _requirement(prefix, "amigo", "III.1") == ("FREE", False, None, None)
    assert _requirement(prefix, "guia-mayor-instructor", "1.2") == ("FREE", False, None, None)


@requires_db
async def test_texts_and_names_are_written_once_and_only_in_spanish(factory):
    prefix, _ = load_drafts(factory, "textos")
    programs = built()
    rows = snapshot(prefix)
    assert [r[2:5] for r in rows if r[0] == "program_translation"] == [
        ("es", f"{prefix} {p.spec.name}", p.description) for p in sorted(programs, key=lambda p: p.spec.slug)]
    assert {r[1:] for r in rows if r[0] == "section"} == {
        (f"{prefix}-{p.spec.slug}", position, s.slug, s.name, "es", s.name)
        for p in programs for position, s in enumerate(p.sections, start=1)}
    texts = [(r[1], r[2], r[3], r[4], *r[9:]) for r in rows if r[0] == "requirement"]
    assert len(texts) == 38 and set(texts) == {
        (f"{prefix}-{p.spec.slug}", r.position, r.label, s.slug, "es", r.text, r.source, r.source_url, r.license)
        for p in programs for s in p.sections for r in s.requirements}
    [text] = [t[5] for t in texts if t[0] == f"{prefix}-amigo" and t[2] == "I.2"]
    assert "'" in text and "%" in text and "\\" in text and "ñ" in text
    # the ids of sections and requirements come from the program's, as in the other importers
    amigo = _program_id(prefix, "amigo")
    [(section, requirement, by_hand)] = _query(
        "SELECT s.id, r.id, md5(p.id::text || ':requirement:1')::uuid FROM programs p"
        " JOIN program_requirements r ON r.program_id = p.id AND r.position = 1"
        " JOIN program_sections s ON s.id = r.section_id WHERE p.id = %s", amigo)
    assert requirement == by_hand == importer.requirement_id(amigo, 1)
    assert section == importer.section_id(amigo, program(programs, "amigo").sections[0].slug)


@requires_db
async def test_each_write_leaves_one_audit_row(factory):
    prefix, _ = load_drafts(factory, "audit")
    [(action, email, details, metadata)] = _query(
        "SELECT action, user_email, details, metadata_json FROM audit_log WHERE entity_type = 'PROGRAM'"
        " AND entity_id = %s", str(_program_id(prefix, "amigo")))
    assert (action, email) == ("PROGRAM_IMPORT", factory.email("importer"))
    assert details == f"created: pathfinders/{prefix}-amigo (import_iad_curriculum)"
    assert len(metadata.pop("content_hash")) == 64
    assert metadata == {"importer": "import_iad_curriculum", "slug": f"{prefix}-amigo", "requirements": 6}


@requires_db
async def test_the_plan_says_what_it_found_and_what_each_program_points_at(factory):
    prefix = f"{factory.prefix}-found"
    honor = seed_honors(prefix)
    with connect() as conn:
        found = importer.plan(conn, built(), prefix=prefix).found
    assert [f["slug"] for f in found] == [f"{prefix}-{p.spec.slug}" for p in built()]
    assert {(f["id"], f["status"], f["updated_at"], f["action"]) for f in found} == {(None, None, None, "created")}
    assert all(f["writes"] for f in found)
    assert snapshot(prefix) == []  # it only reads
    load_drafts(factory, "found")
    with connect() as conn:
        found = importer.plan(conn, built(), prefix=prefix).found
    by_slug = {f["slug"].removeprefix(f"{prefix}-"): f for f in found}
    stored = _query("SELECT p.ministry_id, m.slug, p.id, p.status, p.updated_at FROM programs p"
                    " JOIN ministries m ON m.id = p.ministry_id WHERE p.slug = %s", f"{prefix}-guia-mayor")
    keys = ("ministry_id", "ministry", "id", "status", "updated_at")
    assert [tuple(by_slug["guia-mayor"][key] for key in keys)] == stored
    assert by_slug["guia-mayor"]["action"] == "unchanged"
    assert not any(f["writes"] for f in found)
    with connect() as conn:  # publishing an unchanged draft is writing it
        assert all(f["writes"] for f in importer.plan(conn, built(), prefix=prefix, publish=True).found)
    assert by_slug["guia-mayor"]["targets"] == {"honors": {honor}, "programs": set()}
    assert by_slug["guia-mayor-avanzado"]["targets"] == {"honors": set(), "programs": {by_slug["guia-mayor"]["id"]}}


# ----------------------------------------------------------------------------
# Honors
# ----------------------------------------------------------------------------
def test_honor_names_are_compared_without_case_accents_or_extra_spaces():
    assert importer.normalise("  NUDOS  de\tFantasía ") == importer.normalise("Nudos de fantasia") == "nudos de fantasia"
    assert importer.normalise("Nudos I") != importer.normalise("Nudos II")


@requires_db
async def test_the_report_says_which_honors_were_not_linked_and_why(factory):
    seed_honors(f"{factory.prefix}-informe")
    prefix, report = load_drafts(factory, "informe")
    expected = {
        ("amigo", "II.2"): (["Cometas de papel"], "hay 2 publicadas con ese nombre"),
        ("amigo", "II.3"): (["Faros antiguos"], "no está en el catálogo"),
        ("guia-mayor", "I.2"): (["Nudos de fantasía", "Faros antiguos"], "nombra varias especialidades"),
    }
    assert _not_linked(report, prefix) == expected
    add_honor(prefix, "faros", "Faros antiguos", status="DRAFT")
    _, report = load_drafts(factory, "informe")
    expected["amigo", "II.3"] = (["Faros antiguos"], "no está publicada")
    assert _not_linked(report, prefix) == expected
    assert report["unchanged"] == 16  # the reason is not something that is written


@requires_db
async def test_a_new_homonym_unlinks_on_the_next_run(factory):
    seed_honors(f"{factory.prefix}-homonimo")
    prefix, _ = load_drafts(factory, "homonimo")
    add_honor(prefix, "nudos-2", "Nudos de fantasía")
    _, report = load_drafts(factory, "homonimo")
    assert {slug for slug, action in _actions(report).items() if action == "updated"} == {
        f"{prefix}-amigo", f"{prefix}-guia-mayor"}
    assert (report["updated"], report["unchanged"]) == (2, 14)
    for slug, label in (("amigo", "II.1"), ("guia-mayor", "I.3")):
        assert _requirement(prefix, slug, label) == ("FREE", False, None, None)
        assert _not_linked(report, prefix)[slug, label] == (["Nudos de fantasía"], "hay 2 publicadas con ese nombre")


# ----------------------------------------------------------------------------
# What happens to a program that is already there
# ----------------------------------------------------------------------------
@requires_db
async def test_a_second_run_writes_nothing(factory):
    seed_honors(f"{factory.prefix}-otravez")
    prefix, _ = load_drafts(factory, "otravez")
    before, stamps = snapshot(prefix), _stamps(prefix)
    with connect() as conn:
        assert importer.plan(conn, built(), prefix=prefix).statements == []
    _, report = load_drafts(factory, "otravez")
    assert (report["created"], report["updated"], report["unchanged"]) == (0, 0, 16)
    assert snapshot(prefix) == before and _stamps(prefix) == stamps


@requires_db
async def test_a_foreign_draft_is_rewritten_in_place(factory):
    prefix = f"{factory.prefix}-ajeno"
    with connect() as conn:
        program_id = conn.execute(
            "INSERT INTO programs (ministry_id, kind, slug, code, name, description, image_url, sort_order, authority)"
            " SELECT id, 'CLASS', %s, %s, %s, 'Una descripción ajena', 'https://example.org/amigo.webp', 9, 'NAD'"
            " FROM ministries WHERE slug = 'pathfinders' RETURNING id",
            (f"{prefix}-amigo", f"{prefix}-VIEJO", f"{prefix} Friend")).fetchone()[0]
        section = conn.execute("INSERT INTO program_sections (program_id, position, slug, name)"
                               " VALUES (%s, 1, 'vieja', 'Vieja') RETURNING id", (program_id,)).fetchone()[0]
        requirement = conn.execute("INSERT INTO program_requirements (program_id, section_id, position, label)"
                                   " VALUES (%s, %s, 1, 'I.1') RETURNING id", (program_id, section)).fetchone()[0]
        for locale in ("en", "es"):
            conn.execute("INSERT INTO program_translations (program_id, locale, name) VALUES (%s, %s, 'Friend')",
                         (program_id, locale))
            conn.execute("INSERT INTO program_section_translations (section_id, locale, name) VALUES (%s, %s, 'Old')",
                         (section, locale))
            conn.execute("INSERT INTO program_requirement_texts (requirement_id, locale, description)"
                         " VALUES (%s, %s, 'Old')", (requirement, locale))

    _, report = load_drafts(factory, "ajeno")
    actions = _actions(report)
    assert actions.pop(f"{prefix}-amigo") == "updated" and set(actions.values()) == {"created"}
    assert (report["created"], report["updated"]) == (15, 1)
    assert _query("SELECT id, code, image_url, version, status, name, description, sort_order, authority, source, license"
                  " FROM programs WHERE slug = %s", f"{prefix}-amigo") == [
        (program_id, f"{prefix}-VIEJO", "https://example.org/amigo.webp", 1, "DRAFT", f"{prefix} Amigo", None, 1, "IAD",
         "mundoja.org", "© GC Youth Ministries, permiso pendiente")]
    rows = [r for r in snapshot(prefix) if r[1] == f"{prefix}-amigo"]
    assert [r[2] for r in rows if r[0] == "program_translation"] == ["es"]
    assert [(r[3], r[5]) for r in rows if r[0] == "section"] == [
        (s.slug, "es") for s in program(built(), "amigo").sections]
    assert [(r[3], r[9]) for r in rows if r[0] == "requirement"] == [
        (r.label, "es") for r in program(built(), "amigo").requirements]
    assert _requirement(prefix, "amigo-de-la-naturaleza", "Base")[3] == program_id


@requires_db
async def test_another_importer_in_between_forces_a_rewrite(factory):
    prefix, _ = load_drafts(factory, "entre")
    _execute("INSERT INTO audit_log (action, entity_type, entity_id, user_email, created_at)"
             " VALUES ('PROGRAM_IMPORT', 'PROGRAM', %s, %s, now() + interval '1 second')",
             str(_program_id(prefix, "amigo")), factory.email("otro"))
    _, report = load_drafts(factory, "entre")
    assert (report["created"], report["updated"], report["unchanged"]) == (0, 1, 15)
    assert _actions(report)[f"{prefix}-amigo"] == "updated"


@requires_db
async def test_a_published_or_archived_program_is_never_touched(factory):
    prefix, _ = load_drafts(factory, "publica")
    _execute("UPDATE programs SET status = 'PUBLISHED', published_at = now() WHERE slug = %s", f"{prefix}-companero")
    _execute("UPDATE programs SET status = 'ARCHIVED' WHERE slug = %s", f"{prefix}-explorador")
    touched = {f"{prefix}-companero", f"{prefix}-explorador"}

    def rows() -> tuple:
        return [r for r in snapshot(prefix) if r[1] in touched], [_stamps(prefix)[slug] for slug in sorted(touched)]

    before = rows()
    advanced = {"companero-de-excursionismo", "explorador-de-campo-y-bosque"}
    report = _run(factory, prefix, _reworded({"companero", "explorador"} | advanced))
    assert report["skipped_not_draft"] == [f"{prefix}-companero (PUBLISHED)", f"{prefix}-explorador (ARCHIVED)"]
    assert {slug for slug, action in _actions(report).items() if action == "skipped"} == touched
    assert (report["updated"], report["unchanged"]) == (2, 12)
    assert rows() == before
    # their advanced classes were written again, and still point at them
    for slug, base in (("companero-de-excursionismo", "companero"), ("explorador-de-campo-y-bosque", "explorador")):
        assert _actions(report)[f"{prefix}-{slug}"] == "updated"
        assert _requirement(prefix, slug, "Base") == ("PROGRAM", True, None, _program_id(prefix, base))


@requires_db
async def test_the_highest_version_of_a_slug_is_the_one_that_counts(factory):
    prefix, _ = load_drafts(factory, "version")
    _execute("UPDATE programs SET status = 'ARCHIVED' WHERE slug = %s", f"{prefix}-amigo")
    _execute("INSERT INTO programs (ministry_id, kind, slug, name, version, previous_version_id)"
             " SELECT ministry_id, kind, slug || '-v2', name, 2, id FROM programs WHERE slug = %s", f"{prefix}-amigo")
    _, report = load_drafts(factory, "version")
    assert report["skipped_not_draft"] == [] and _actions(report)[f"{prefix}-amigo"] == "updated"
    second = _program_id(prefix, "amigo-v2")
    assert _query("SELECT version, status, authority FROM programs WHERE id = %s", second) == [(2, "DRAFT", "IAD")]
    # its advanced class followed it to the new version
    assert _requirement(prefix, "amigo-de-la-naturaleza", "Base")[3] == second


@requires_db
async def test_a_missing_ministry_stops_everything(factory):
    prefix = f"{factory.prefix}-sinmin"
    programs = built()
    programs[-1] = replace(programs[-1], spec=replace(programs[-1].spec, ministry="no-existe"))
    with connect() as conn:
        with pytest.raises(importer.ImportError_, match="no-existe"):
            importer.run(conn, programs, prefix=prefix)
        conn.commit()  # on purpose: nothing had been written
    assert snapshot(prefix) == []


@requires_db
async def test_a_code_held_by_another_program_stops_everything(factory):
    prefix = f"{factory.prefix}-codigo"
    _execute("INSERT INTO programs (ministry_id, kind, slug, code, name)"
             " SELECT id, 'CURRICULUM', %s, %s, %s FROM ministries WHERE slug = 'master-guides'",
             f"{prefix}-otro", f"{prefix}-GUIA-MAYOR-AV", f"{prefix} Otro")
    before = snapshot(prefix)
    with connect() as conn:
        with pytest.raises(importer.ImportError_) as error:
            importer.run(conn, built(), prefix=prefix)
        conn.commit()  # on purpose: nothing had been written
    message = str(error.value)
    assert all(name in message for name in (
        f"{prefix}-guia-mayor-avanzado:", f"{prefix}-GUIA-MAYOR-AV ", f"{prefix}-otro"))
    assert snapshot(prefix) == before and len([r for r in before if r[0] == "program"]) == 1


# ----------------------------------------------------------------------------
# Publishing
# ----------------------------------------------------------------------------
def _statuses(prefix: str) -> dict[str, str]:
    rows = _query("SELECT slug, status FROM programs WHERE slug LIKE %s", f"{prefix}-%")
    return {slug.removeprefix(f"{prefix}-"): status for slug, status in rows}


@requires_db
async def test_publish_publishes_basics_and_advanced_together(factory):
    prefix, report = load_drafts(factory, "lanza", publish=True)
    assert (report["created"], report["published"]) == (16, 16)
    assert _query("SELECT count(*) FROM programs WHERE slug LIKE %s AND status = 'PUBLISHED'"
                  " AND published_at IS NOT NULL AND updated_at = published_at", f"{prefix}-%") == [(16,)]
    rows = _query("SELECT p.slug, a.user_email, a.metadata_json FROM audit_log a"
                  " JOIN programs p ON p.id::text = a.entity_id"
                  " WHERE a.action = 'PROGRAM_PUBLISH' AND p.slug LIKE %s", f"{prefix}-%")
    assert len(rows) == 16
    assert {slug: (email, metadata) for slug, email, metadata in rows}[f"{prefix}-amigo"] == (
        factory.email("importer"), {"importer": "import_iad_curriculum", "slug": f"{prefix}-amigo", "version": 1,
                                    "authority": "IAD", "requirements": 6})
    _, report = load_drafts(factory, "lanza", publish=True)
    assert (report["published"], len(report["skipped_not_draft"])) == (0, 16)


@requires_db
async def test_publish_takes_the_drafts_that_did_not_change(factory):
    prefix, report = load_drafts(factory, "luego")
    assert report["published"] == 0 and set(_statuses(prefix).values()) == {"DRAFT"}
    _, report = load_drafts(factory, "luego", publish=True)
    assert (report["unchanged"], report["published"]) == (16, 16)
    assert set(_statuses(prefix).values()) == {"PUBLISHED"}


@requires_db
async def test_a_published_basic_is_skipped_and_its_advanced_still_points_at_it(factory):
    prefix, _ = load_drafts(factory, "publica-base")
    _execute("UPDATE programs SET status = 'PUBLISHED', published_at = now() WHERE slug = %s", f"{prefix}-amigo")
    _, report = load_drafts(factory, "publica-base", publish=True)
    assert _actions(report)[f"{prefix}-amigo"] == "skipped" and report["published"] == 15
    assert _statuses(prefix)["amigo-de-la-naturaleza"] == "PUBLISHED"
    assert _requirement(prefix, "amigo-de-la-naturaleza", "Base")[3] == _program_id(prefix, "amigo")


@requires_db
async def test_publish_stops_when_a_target_cannot_be_published(factory):
    prefix, _ = load_drafts(factory, "publica-no")
    _execute("UPDATE programs SET status = 'ARCHIVED' WHERE slug = %s", f"{prefix}-guia-mayor")
    before = _statuses(prefix)
    with connect() as conn:
        with pytest.raises(importer.ImportError_) as error:
            importer.run(conn, built(), prefix=prefix, operator=factory.email("importer"), publish=True)
        conn.commit()  # on purpose: nothing had been written
    assert str(error.value) == (f"{prefix}-guia-mayor-avanzado: no se puede publicar: 1.2:"
                                " el programa de destino no está publicado")
    assert _statuses(prefix) == before
    assert set(before.values()) == {"DRAFT", "ARCHIVED"}


@requires_db
async def test_publish_stops_at_a_program_without_requirements(factory):
    prefix = f"{factory.prefix}-vacio"
    programs = built()
    programs[0] = replace(programs[0], sections=())
    with connect() as conn:
        with pytest.raises(importer.ImportError_, match=f"{prefix}-amigo: no se puede publicar: no tiene requisitos"):
            importer.run(conn, programs, prefix=prefix, publish=True)
        conn.commit()
    assert snapshot(prefix) == []


@requires_db
async def test_a_program_published_between_the_plan_and_the_write_stops_everything(factory, monkeypatch):
    prefix, _ = load_drafts(factory, "carrera")
    plan, after = importer.plan, []

    def plan_and_someone_publishes(*args, **kwargs):
        planned = plan(*args, **kwargs)
        assert planned.statements
        _execute("UPDATE programs SET status = 'PUBLISHED', published_at = now() WHERE slug = %s", f"{prefix}-amigo")
        after.append((snapshot(prefix), _stamps(prefix)))
        return planned

    monkeypatch.setattr(importer, "plan", plan_and_someone_publishes)
    with connect() as conn:
        with pytest.raises(importer.ImportError_) as error:
            importer.run(conn, _reworded({"companero", "amigo"}), prefix=prefix, operator=factory.email("importer"))
        conn.commit()  # on purpose: nothing had been written
    assert str(error.value) == ("la base cambió desde que se leyó y no se ha escrito nada:"
                                " vuelve a correr el importador")
    assert [(snapshot(prefix), _stamps(prefix))] == after
    assert _statuses(prefix)["amigo"] == "PUBLISHED"


# ----------------------------------------------------------------------------
# The same change as a SQL file
# ----------------------------------------------------------------------------
def _render(factory, prefix: str, programs: list, **kwargs) -> str:
    """The SQL file of the plan. The connection it is computed on is rolled back."""
    with connect() as conn:
        planned = importer.plan(conn, programs, prefix=prefix, operator=factory.email("importer"), **kwargs)
        sql = importer.render_sql(conn, planned)
        conn.rollback()
    return sql


def _apply(sql: str) -> None:
    """What applying the file does: the whole text, on a connection that opens no transaction of its own."""
    with connect() as conn:
        conn.autocommit = True
        try:
            conn.execute(sql)
        except psycopg.Error:
            conn.execute("ROLLBACK")
            raise


def _untagged(prefix: str) -> list[tuple]:
    """The snapshot without the prefix and without the ids of the programs."""
    rows = [row[:2] + row[3:] if row[0] == "program" else row for row in snapshot(prefix)]
    return [tuple(value.replace(prefix, "") if isinstance(value, str) else value for value in row) for row in rows]


@requires_db
async def test_the_sql_file_leaves_what_commit_leaves(factory):
    prefix = f"{factory.prefix}-sqla"
    seed_honors(prefix)
    sql = _render(factory, prefix, built())
    assert snapshot(prefix) == []  # rendering writes nothing
    _apply(sql)
    seed_honors(f"{factory.prefix}-sqlb")
    committed, _ = load_drafts(factory, "sqlb")
    assert _untagged(prefix) == _untagged(committed) != []
    [text] = [r[10] for r in snapshot(prefix) if r[:4] == ("requirement", f"{prefix}-amigo", 2, "I.2")]
    assert all(character in text for character in "'%\\ñ")
    assert _run(factory, prefix, built())["unchanged"] == 16


@requires_db
async def test_the_sql_file_rewrites_drafts(factory):
    prefix, _ = load_drafts(factory, "sqlotra")
    programs = _reworded({"amigo", "guia-mayor"})
    ids = {r[1]: r[2] for r in snapshot(prefix) if r[0] == "program"}
    _apply(_render(factory, prefix, programs))
    assert {r[1]: r[2] for r in snapshot(prefix) if r[0] == "program"} == ids
    assert _run(factory, prefix, programs)["unchanged"] == 16


@requires_db
async def test_the_sql_file_can_publish(factory):
    prefix = f"{factory.prefix}-sqlpub"
    seed_honors(prefix)
    _apply(_render(factory, prefix, built(), publish=True))
    assert list(_statuses(prefix).values()) == ["PUBLISHED"] * 16


@requires_db
async def test_the_sql_file_is_one_transaction(factory):
    lines = _render(factory, f"{factory.prefix}-sqltx", built()).splitlines()
    assert (lines[0], lines[-1]) == ("BEGIN;", "COMMIT;")
    assert (lines.count("BEGIN;"), lines.count("COMMIT;")) == (1, 1)
    assert not any(line.startswith("\\") for line in lines)
    assert lines[1] == "SET LOCAL client_encoding = 'UTF8';"  # whatever the client that applies it says


_ARCHIVE = "UPDATE programs SET status = 'ARCHIVED' WHERE slug = %(prefix)s || '-amigo'"
_ARCHIVE_HONOR = "UPDATE honors SET status = 'ARCHIVED' WHERE slug = %(prefix)s || '-nudos'"
_CREATE = ("INSERT INTO programs (ministry_id, kind, slug, code, name, version) SELECT id, 'CLASS', %(prefix)s || '{}',"
           " %(prefix)s || '{}', %(prefix)s, {} FROM ministries WHERE slug = 'pathfinders'")
# what the plan was for -> what changes before the file is applied. Statuses change alone, without updated_at.
STALE = {
    "publicado": ("rewrite", "UPDATE programs SET status = 'PUBLISHED' WHERE slug = %(prefix)s || '-amigo'"),
    "reescrito": ("rewrite", "UPDATE programs SET updated_at = now() WHERE slug = %(prefix)s || '-amigo'"),
    "versión nueva": ("rewrite", _CREATE.format("-amigo-v2", "-V2", 2)),
    "creado": ("create", _CREATE.format("-amigo", "-OTRO", 1)),
    "creado, versión 2": ("create", _CREATE.format("-amigo-v2", "-V2", 2)),
    "especialidad": ("create", _ARCHIVE_HONOR),
    "archivado antes de publicar": ("publish", _ARCHIVE),
    "especialidad antes de publicar": ("publish", _ARCHIVE_HONOR),
    "destino que el plan no escribe": ("publish the rest", _ARCHIVE),
}


@requires_db
@pytest.mark.parametrize("change", STALE)
async def test_a_stale_sql_file_writes_nothing(factory, change):
    purpose, sql_change = STALE[change]
    label = f"viejo{list(STALE).index(change)}"
    prefix = f"{factory.prefix}-{label}"
    seed_honors(prefix)
    if purpose != "create":
        load_drafts(factory, label)
    if purpose == "publish the rest":
        _execute("UPDATE programs SET status = 'PUBLISHED' WHERE slug = %s", f"{prefix}-amigo")
    programs = _reworded({p.spec.slug for p in built()}) if purpose == "rewrite" else built()
    sql = _render(factory, prefix, programs, publish=purpose.startswith("publish"))
    with connect() as conn:
        conn.execute(sql_change, {"prefix": prefix})
    before = snapshot(prefix), _stamps(prefix)
    with pytest.raises(psycopg.errors.RaiseException) as error:
        _apply(sql)
    assert "No se ha escrito nada" in str(error.value)
    assert (snapshot(prefix), _stamps(prefix)) == before


@requires_db
async def test_a_code_taken_after_the_plan_undoes_the_whole_file(factory):
    prefix = f"{factory.prefix}-sqlcod"
    sql = _render(factory, prefix, built())
    with connect() as conn:
        conn.execute(_CREATE.format("-otro", "-GUIA", 1), {"prefix": prefix})
    before = snapshot(prefix)
    with pytest.raises(psycopg.errors.UniqueViolation, match="programs_ministry_code_key"):
        _apply(sql)
    assert snapshot(prefix) == before


@requires_db
async def test_nobody_can_change_a_program_between_the_guard_and_the_end_of_the_file(factory):
    prefix, _ = load_drafts(factory, "sqlcandado")
    begin_and_guard = _render(factory, prefix, built(), publish=True).split("$guarda$;")[0] + "$guarda$;"
    with connect() as conn, connect() as other:
        conn.execute(begin_and_guard)
        other.execute("SET lock_timeout = '200ms'")
        with pytest.raises(psycopg.errors.LockNotAvailable):
            other.execute(_ARCHIVE, {"prefix": prefix})
        other.rollback()
        conn.rollback()


def test_the_file_is_not_written_inside_the_repository(tmp_path):
    inside = BACKEND_DIR / "migrations" / "x.sql"
    with pytest.raises(importer.ImportError_, match="repositorio"):
        importer.write_sql(inside, "")
    assert not inside.exists()
    link = tmp_path / "enlace"
    link.symlink_to(BACKEND_DIR)
    with pytest.raises(importer.ImportError_, match="repositorio"):
        importer.write_sql(link / "x.sql", "")
    assert not (BACKEND_DIR / "x.sql").exists()
    with pytest.raises(importer.ImportError_, match="no existe la carpeta"):
        importer.write_sql(tmp_path / "no-existe" / "x.sql", "")
    importer.write_sql(tmp_path / "x.sql", "-- ñ\n")
    assert (tmp_path / "x.sql").read_bytes() == "-- ñ\n".encode()


# ----------------------------------------------------------------------------
# What the API does with these programs
# ----------------------------------------------------------------------------
@requires_db
async def test_the_route_applies_the_same_checks(client, factory):
    honor = seed_honors(f"{factory.prefix}-ruta")
    prefix, _ = load_drafts(factory, "ruta")
    assert _requirement(prefix, "guia-mayor", "I.3")[2] == honor  # the route has a target honor to check
    master = await factory.user("ruta-master", "MASTER_GC")

    async def publish(slug: str):
        return await client.post(f"/api/v1/programs/{_program_id(prefix, slug)}/publish", headers=master["headers"])

    refused = await publish("amigo-de-la-naturaleza")
    assert refused.status_code == 409 and "Base" in refused.json()["detail"]
    for slug in ("amigo", "amigo-de-la-naturaleza", "guia-mayor"):  # guia-mayor: its honor is of pathfinders
        response = await publish(slug)
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "PUBLISHED"


@requires_db
async def test_another_language_gets_the_spanish_text(client, factory):
    prefix, _ = load_drafts(factory, "idioma", publish=True)
    amigo = program(built(), "amigo")
    for locale in ("en", "pt-BR"):
        listed = await client.get("/api/v1/programs", params={"ministry": "pathfinders", "locale": locale})
        assert listed.status_code == 200, listed.text
        [item] = [p for p in listed.json() if p["slug"] == f"{prefix}-amigo"]
        assert (item["name"], item["requirement_count"]) == (f"{prefix} Amigo", 6)
        detail = (await client.get(f"/api/v1/programs/{item['id']}", params={"locale": locale})).json()
        assert detail["locale"] == "es"
        assert [s["name"] for s in detail["sections"]] == [s.name for s in amigo.sections]
        assert [r["description"] for s in detail["sections"] for r in s["requirements"]] == [
            r.text for r in amigo.requirements]


async def _club_of(factory, label: str, monkeypatch) -> tuple[dict, dict]:
    """(a member, the director of their club), with an issuer to certify honors."""
    association = await factory.org(f"{label}-assoc", "association")
    club = await factory.org(f"{label}-club", "club", association)
    issuer = await factory.org(f"{label}-issuer", "association")
    code = f"{factory.prefix}-{label}"
    _execute("UPDATE organizations SET code = %s WHERE id = %s", code, issuer["id"])
    monkeypatch.setattr(settings, "ISSUER_ORGANIZATION_CODE", code)
    return (await factory.user(f"{label}-member", "STUDENT", club["id"]),
            await factory.user(f"{label}-director", "CLUB_DIRECTOR", club["id"]))


def _earnable(prefix: str) -> dict:
    """The honors of the source; the linked one with a requirement, so that it can be earned."""
    honor = seed_honors(prefix)
    _execute("INSERT INTO honor_requirements (honor_id, position, description, is_theoretical, locale)"
             " VALUES (%s, 1, 'Requisito único', true, 'es')", honor)
    return {"id": str(honor)}


def _position(slug: str, label: str) -> int:
    return next(r.position for r in program(built(), slug).requirements if r.label == label)


@requires_db
async def test_a_master_guide_requirement_is_completed_by_a_pathfinder_honor(client, factory, monkeypatch):
    member, director = await _club_of(factory, "gm", monkeypatch)
    honor = _earnable(f"{factory.prefix}-gm")
    prefix, _ = load_drafts(factory, "gm", publish=True)
    await _certified_honor(client, member, honor, director)

    enrollment = await _enroll_program(client, member, {"id": str(_program_id(prefix, "guia-mayor"))})
    [done] = [r for r in enrollment["requirements"] if r["position"] == _position("guia-mayor", "I.3")]
    assert (done["status"], done["completed_via"]) == ("COMPLETE", "HONOR")


@requires_db
async def test_a_class_can_be_finished_by_signing(client, factory, monkeypatch):
    member, director = await _club_of(factory, "firma", monkeypatch)
    honor = _earnable(f"{factory.prefix}-firma")
    prefix, _ = load_drafts(factory, "firma", publish=True)
    await _certified_honor(client, member, honor, director)
    enrollment = await _enroll_program(client, member, {"id": str(_program_id(prefix, "amigo"))})
    url = f"{ENROLLMENTS}/{enrollment['id']}/requirements"

    hours = _position("amigo", "III.1")
    signed = [r["position"] for r in enrollment["requirements"] if r["status"] != "COMPLETE"]
    assert len(signed) == 5 and hours in signed
    for position in signed:
        sent = await client.put(f"{url}/{position}", json={"status": "SUBMITTED", "member_note": "Hecho"},
                                headers=member["headers"])
        assert sent.status_code == 200, sent.text
        reviewed = await client.post(f"{url}/{position}/review", json={"verdict": "COMPLETE"},
                                     headers=director["headers"])
        assert reviewed.status_code == 200, reviewed.text
    assert (await _detail(client, member, enrollment["id"]))["status"] == "READY"


# ----------------------------------------------------------------------------
# What is stored, against the source
# ----------------------------------------------------------------------------
def _check(prefix: str) -> list[str]:
    """What --check would say. No line may carry a line of a requirement or a description."""
    with connect() as conn:
        differences = importer.check(conn, built(), prefix=prefix)
    texts = [line for p in built() for r in p.requirements for line in r.text.split("\n")]
    texts += [p.description for p in built() if p.description]
    assert not any(text in line for text in texts for line in differences)
    return differences


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


@requires_db
async def test_check_passes_after_a_load_and_after_publishing(factory):
    seed_honors(f"{factory.prefix}-igual")
    prefix, _ = load_drafts(factory, "igual")
    before, stamps = snapshot(prefix), _stamps(prefix)
    assert _check(prefix) == []
    assert (snapshot(prefix), _stamps(prefix)) == (before, stamps)  # it only reads
    load_drafts(factory, "igual", publish=True)
    assert _check(prefix) == []


_OF = "(SELECT id FROM programs WHERE slug = %(prefix)s || '-{}')"
_ROW = ("(SELECT r.id FROM program_requirements r JOIN programs p ON p.id = r.program_id"
        " WHERE p.slug = %(prefix)s || '-{}' AND r.label = '{}')")
_TEXT = "UPDATE program_requirement_texts SET {} WHERE requirement_id = " + _ROW
_EXTRA = ("INSERT INTO program_requirements (program_id, section_id, position, label)"
          " SELECT program_id, section_id, 99, '{}' FROM program_requirements WHERE id = " + _ROW)
_SECTION = "(SELECT id FROM program_sections WHERE program_id = " + _OF + " AND position = 1)"
_PROGRAM = "UPDATE programs SET {} WHERE slug = %(prefix)s || '-amigo'"
_TRANSLATION = "UPDATE program_translations SET {} WHERE program_id = " + _OF.format("amigo")
_REQUIREMENT = "UPDATE program_requirements SET {} WHERE id = " + _ROW

# one statement after a load -> what the only line says
CHANGES = {
    "texto": (_TEXT.format("description = description || 's'", "amigo", "I.1"), "amigo I.1: el texto"),
    "sin texto": ("DELETE FROM program_requirement_texts WHERE requirement_id = " + _ROW.format("amigo", "I.1"),
                  "amigo I.1: el texto"),
    "instrucciones": (_TEXT.format("instructions = 'Algo más'", "amigo", "I.1"), "amigo I.1: tiene instrucciones"),
    "requisito borrado": ("DELETE FROM program_requirements WHERE id = " + _ROW.format("amigo", "II.2"),
                          "amigo II.2: falta"),
    "requisito de más": (_EXTRA.format("IX.9", "amigo", "I.1"), "amigo IX.9: no está en la fuente"),
    "rótulo repetido": (_EXTRA.format("I.1", "amigo", "I.1"), "amigo I.1: no está en la fuente"),
    "posición": ("UPDATE program_requirements SET position = 99 WHERE id = " + _ROW.format("amigo", "I.1"),
                 "amigo I.1: está en la posición 99"),
    "de sección": ("UPDATE program_requirements SET section_id = (SELECT id FROM program_sections WHERE program_id = "
                   + _OF.format("amigo") + " AND position = 2) WHERE id = " + _ROW.format("amigo", "I.1"),
                   "amigo I.1: está en otra sección"),
    "sección renombrada": ("UPDATE program_sections SET name = 'Otro' WHERE id = " + _SECTION.format("amigo"),
                           "amigo, sección {section}: el nombre"),
    "traducción de la sección": ("UPDATE program_section_translations SET name = 'Otro' WHERE section_id = "
                                 + _SECTION.format("amigo"), "amigo, sección {section}: el nombre en es"),
    "sección de más": ("INSERT INTO program_sections (program_id, position, slug, name) SELECT id, 99, 'sobra', 'Sobra'"
                       " FROM programs WHERE slug = %(prefix)s || '-amigo'",
                       "amigo, sección sobra: no está en la fuente"),
    "autoridad": ("UPDATE programs SET authority = 'NAD' WHERE slug = %(prefix)s || '-amigo'", "amigo: la autoridad"),
    "descripción vaciada": ("UPDATE programs SET description = NULL"
                            " WHERE slug = %(prefix)s || '-viajero-al-aire-libre'",
                            "viajero-al-aire-libre: la descripción"),
    "traducción de la descripción": ("UPDATE program_translations SET description = 'Otra' WHERE program_id = "
                                     + _OF.format("amigo"), "amigo: la descripción en es"),
    "inglés en un requisito": ("INSERT INTO program_requirement_texts (requirement_id, locale, description)"
                               " SELECT id, 'en', 'Other' FROM program_requirements WHERE id = "
                               + _ROW.format("amigo", "I.1"), "amigo I.1: hay un texto en «en»"),
    "inglés en una sección": ("INSERT INTO program_section_translations (section_id, locale, name)"
                              " SELECT id, 'en', 'Other' FROM program_sections WHERE id = " + _SECTION.format("amigo"),
                              "amigo, sección {section}: hay un texto en «en»"),
    "inglés en el programa": ("INSERT INTO program_translations (program_id, locale, name) SELECT id, 'en', 'Other'"
                              " FROM programs WHERE slug = %(prefix)s || '-amigo'", "amigo: hay un texto en «en»"),
    "tipo del programa": (_PROGRAM.format("kind = 'CURRICULUM'"), "amigo: el tipo no es CLASS"),
    "quién inviste": (_PROGRAM.format("issuer_level = 'ASSOCIATION'"), "amigo: el nivel que inviste no es CLUB"),
    "orden": (_PROGRAM.format("sort_order = 99"), "amigo: el orden no es 1"),
    "fuente del programa": (_PROGRAM.format("source = NULL"), "amigo: la fuente no es mundoja.org"),
    "enlace del programa": (_PROGRAM.format("source_url = 'https://example.org/'"),
                            "amigo: el enlace de la fuente no es"),
    "licencia del programa": (_PROGRAM.format("license = 'Otra'"), "amigo: la licencia no es"),
    "nombre": (_PROGRAM.format("name = 'Otro'"), "amigo: el nombre no coincide"),
    "nombre sin su prefijo": (_PROGRAM.format("name = 'Amigo'"), "amigo: el nombre no coincide"),
    "traducción del nombre": (_TRANSLATION.format("name = 'Otro'"), "amigo: el nombre en es"),
    "fuente de la traducción": (_TRANSLATION.format("source = 'otra'"), "amigo: la fuente en es"),
    "enlace de la traducción": (_TRANSLATION.format("source_url = NULL"), "amigo: el enlace de la fuente en es"),
    "licencia de la traducción": (_TRANSLATION.format("license = NULL"), "amigo: la licencia en es"),
    # its description is None in the source too: the missing row is what differs
    "sin traducción": ("DELETE FROM program_translations WHERE program_id = " + _OF.format("amigo"),
                       "amigo: falta la traducción en es"),
    "fuente de un requisito": (_TEXT.format("source = 'adventist.club'", "amigo", "I.1"),
                               "amigo I.1: la fuente del texto no es mundoja.org"),
    "enlace de un requisito": (_TEXT.format("source_url = NULL", "amigo", "I.1"),
                               "amigo I.1: el enlace de la fuente del texto no es"),
    "licencia de un requisito": (_TEXT.format("license = NULL", "amigo", "I.1"),
                                 "amigo I.1: la licencia del texto no es"),
    "evidencia de más": (_REQUIREMENT.format("evidence_required = true", "amigo", "I.1"),
                         "amigo I.1: pide evidencia, y un requisito FREE no la pide"),
    "horas": (_REQUIREMENT.format("kind = 'HOURS', target_quantity = 1, activity_category = 'SERVICE'",
                                  "amigo", "III.1"),
              "amigo III.1: es de tipo HOURS"),
    "otro programa de destino": (
        _REQUIREMENT.format("target_program_id = " + _OF.format("guia-mayor-instructor"), "guia-mayor-avanzado", "1.2"),
        "guia-mayor-avanzado 1.2: no pide el programa guia-mayor"),
    "sin programa de destino": (
        _REQUIREMENT.format("kind = 'FREE', evidence_required = false, target_program_id = NULL",
                            "guia-mayor-avanzado", "1.2"),
        "guia-mayor-avanzado 1.2: no pide el programa guia-mayor"),
    "un programa que la fuente no pide": (
        _REQUIREMENT.format("kind = 'PROGRAM', evidence_required = true, target_program_id = "
                            + _OF.format("companero"), "amigo", "I.1"),
        "amigo I.1: pide un programa, y en la fuente no"),
}


@requires_db
@pytest.mark.parametrize("change", CHANGES)
async def test_check_sees_every_difference(factory, change):
    sql, expected = CHANGES[change]
    label = f"dif{list(CHANGES).index(change)}"
    prefix, _ = load_drafts(factory, label)
    with connect() as conn:
        assert conn.execute(sql, {"prefix": prefix}).rowcount == 1
    [line] = _check(prefix)
    section = program(built(), "amigo").sections[0].slug
    assert f"{prefix}-{expected.format(section=section)}" in line


@requires_db
async def test_check_gives_the_start_of_both_hashes(factory):
    prefix, _ = load_drafts(factory, "huella")
    _execute("UPDATE program_requirement_texts SET description = 'Cambiado' WHERE requirement_id = ("
             "SELECT r.id FROM program_requirements r JOIN programs p ON p.id = r.program_id"
             " WHERE p.slug = %s AND r.label = 'I.1')", f"{prefix}-amigo")
    text = next(r.text for r in program(built(), "amigo").requirements if r.label == "I.1")
    assert _check(prefix) == [
        f"{prefix}-amigo I.1: el texto no coincide (guardado {_digest('Cambiado')}, fuente {_digest(text)})"]


_BASE = _ROW.format("amigo-de-la-naturaleza", "Base")
_BASE_CHANGES = {
    "texto": (_TEXT.format("description = description || ' Ya.'", "amigo-de-la-naturaleza", "Base"),
              "amigo-de-la-naturaleza Base: el texto"),
    "destino": ("UPDATE program_requirements SET target_program_id = " + _OF.format("companero")
                + " WHERE id = " + _BASE,
                "amigo-de-la-naturaleza Base: no pide la clase básica"),
    "tipo": ("UPDATE program_requirements SET kind = 'FREE', target_program_id = NULL WHERE id = " + _BASE,
             "amigo-de-la-naturaleza Base: no pide la clase básica"),
    "fuente": (_TEXT.format("source = 'mundoja.org'", "amigo-de-la-naturaleza", "Base"),
               "amigo-de-la-naturaleza Base: la fuente del texto no es adventist.club"),
    "enlace": (_TEXT.format("source_url = 'https://example.org/'", "amigo-de-la-naturaleza", "Base"),
               "amigo-de-la-naturaleza Base: el enlace de la fuente del texto debía quedar sin valor"),
    "licencia": (_TEXT.format("license = 'Otra'", "amigo-de-la-naturaleza", "Base"),
                 "amigo-de-la-naturaleza Base: la licencia del texto debía quedar sin valor"),
    "evidencia": ("UPDATE program_requirements SET evidence_required = false WHERE id = " + _BASE,
                  "amigo-de-la-naturaleza Base: no pide evidencia, y un requisito PROGRAM la pide"),
    "posición": ("UPDATE program_requirements SET position = 99 WHERE id = " + _BASE,
                 "amigo-de-la-naturaleza Base: está en la posición 99"),
    "borrada": ("DELETE FROM program_requirements WHERE id = " + _BASE, "amigo-de-la-naturaleza Base: falta"),
    "en una clase básica": (
        "WITH nueva AS (INSERT INTO program_requirements (program_id, section_id, position, label, kind,"
        " target_program_id) SELECT r.program_id, r.section_id, 99, 'Base', 'PROGRAM', " + _OF.format("companero")
        + " FROM program_requirements r WHERE r.id = " + _ROW.format("amigo", "I.1") + " RETURNING id)"
        " INSERT INTO program_requirement_texts (requirement_id, locale, description, source)"
        " SELECT nueva.id, 'es', t.description, t.source FROM nueva, program_requirement_texts t"
        " WHERE t.requirement_id = " + _BASE, "amigo Base: no está en la fuente"),
}


@requires_db
@pytest.mark.parametrize("change", _BASE_CHANGES)
async def test_the_base_row_is_exempt_by_rule(factory, change):
    sql, expected = _BASE_CHANGES[change]
    label = f"base{list(_BASE_CHANGES).index(change)}"
    prefix, _ = load_drafts(factory, label)
    with connect() as conn:
        assert conn.execute(sql, {"prefix": prefix}).rowcount == 1
    [line] = _check(prefix)
    assert f"{prefix}-{expected}" in line


@requires_db
async def test_check_looks_at_the_highest_version_and_a_base_may_point_at_an_earlier_one(factory):
    prefix, _ = load_drafts(factory, "nueva", publish=True)
    _execute("INSERT INTO programs (ministry_id, kind, slug, name, version, previous_version_id, authority,"
             " description) SELECT ministry_id, kind, slug || '-v2', name, 2, id, authority, description"
             " FROM programs WHERE slug = %s", f"{prefix}-amigo")
    differences = _check(prefix)
    assert differences and all(line.startswith(f"{prefix}-amigo-v2") for line in differences)


def _add_version(prefix: str, slug: str) -> None:
    """An empty DRAFT above the only version of a program."""
    _execute("INSERT INTO programs (ministry_id, kind, slug, name, version, previous_version_id)"
             " SELECT ministry_id, kind, slug || '-v2', name, 2, id FROM programs WHERE slug = %s", f"{prefix}-{slug}")


@requires_db
async def test_check_passes_with_a_loaded_second_version(factory):
    prefix, _ = load_drafts(factory, "segunda", publish=True)
    for slug in ("amigo", "guia-mayor"):  # what asks for them is published and keeps pointing at the first version
        _add_version(prefix, slug)
    _, report = load_drafts(factory, "segunda")
    assert (report["updated"], len(report["skipped_not_draft"])) == (2, 14)
    assert _check(prefix) == []


@requires_db
async def test_check_compares_the_evidence_of_a_specialty_but_not_the_link(factory):
    seed_honors(f"{factory.prefix}-enlace")
    prefix, _ = load_drafts(factory, "enlace")
    change = _REQUIREMENT.format("evidence_required = false", "amigo", "II.1")
    with connect() as conn:
        assert conn.execute(change, {"prefix": prefix}).rowcount == 1
    [line] = _check(prefix)
    assert line == f"{prefix}-amigo II.1: no pide evidencia, y un requisito HONOR la pide"
    # which specialty, or none, depends on the honor catalogue: not compared
    with connect() as conn:
        conn.execute(_REQUIREMENT.format("kind = 'FREE', target_honor_id = NULL", "amigo", "II.1"), {"prefix": prefix})
    assert _check(prefix) == []


@requires_db
async def test_check_reports_a_catalogue_that_was_never_loaded(factory):
    prefix = f"{factory.prefix}-nada"
    assert _check(prefix) == [f"{prefix}-{p.spec.slug}: no está en la base" for p in built()]


@requires_db
def test_the_check_command_exits_with_an_error_when_something_differs(monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    counts = "SELECT (SELECT count(*) FROM programs), (SELECT count(*) FROM audit_log)"
    before = _query(counts)
    with pytest.raises(SystemExit) as error:
        importer.main(["--data-dir", str(FIXTURES), "--check"])
    assert error.value.code == 1
    assert capsys.readouterr().out.splitlines() == [f"{p.spec.slug}: no está en la base" for p in built()]
    assert _query(counts) == before


def test_the_check_command_says_what_it_compared(monkeypatch, capsys):
    class Connection:
        def rollback(self):
            pass

    monkeypatch.setenv("DATABASE_URL", "postgresql://nowhere/none")
    monkeypatch.setattr(importer, "connect", lambda url: contextlib.nullcontext(Connection()))
    monkeypatch.setattr(importer, "check", lambda conn, programs: [])
    monkeypatch.setattr(importer, "compared", lambda conn, programs: [(p.spec.slug, 1, "DRAFT", 1) for p in programs])
    importer.main(["--data-dir", str(FIXTURES), "--check"])
    assert capsys.readouterr().out == (
        "Sin diferencias: 16 programas (16 DRAFT), 32 requisitos de la fuente y 6 «Base».\n")


@requires_db
async def test_the_check_command_says_which_version_and_status_it_compared(factory, monkeypatch, capsys):
    prefix, _ = load_drafts(factory, "estados", publish=True)
    _add_version(prefix, "amigo")
    load_drafts(factory, "estados")
    _execute("UPDATE programs SET status = 'ARCHIVED' WHERE slug = %s", f"{prefix}-lider-juvenil")
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    for name in ("check", "compared"):
        monkeypatch.setattr(importer, name, functools.partial(getattr(importer, name), prefix=prefix))
    importer.main(["--data-dir", str(FIXTURES), "--check"])
    assert capsys.readouterr().out.splitlines() == [
        "Sin diferencias: 16 programas (1 DRAFT, 14 PUBLISHED, 1 ARCHIVED), 32 requisitos de la fuente y 6 «Base».",
        f"{prefix}-amigo-v2: hay 2 versiones de este programa; se comparó la 2, que está en DRAFT."]


def test_check_is_a_mode_of_its_own_and_needs_a_database(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(importer, "connect", lambda url: pytest.fail("no debía conectar"))
    monkeypatch.setenv("DATABASE_URL", "postgresql://nowhere/none")
    for other in (["--commit"], ["--dry-run"], ["--sql-out", str(tmp_path / "x.sql")], ["--publish"]):
        with pytest.raises(SystemExit) as error:
            importer.main(["--data-dir", str(FIXTURES), "--check", *other])
        assert error.value.code == 2, other
    monkeypatch.delenv("DATABASE_URL")
    with pytest.raises(SystemExit, match="Set DATABASE_URL"):
        importer.main(["--data-dir", str(FIXTURES), "--check"])


# ----------------------------------------------------------------------------
# The command line
# ----------------------------------------------------------------------------
@requires_db
def test_the_command_line_is_a_rehearsal_by_default(monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    counts = "SELECT (SELECT count(*) FROM programs), (SELECT count(*) FROM audit_log)"
    before = _query(counts)
    importer.main(["--data-dir", str(FIXTURES)])
    out = capsys.readouterr().out
    assert "SIMULACRO: nada se ha escrito (ROLLBACK)" in out
    assert "youth/lider-juvenil: created, 4 secciones, 6 requisitos, FREE 6, HONOR 0, PROGRAM 0" in out
    assert "I.2: Nudos de fantasía, Faros antiguos (nombra varias especialidades)" in out
    assert _query(counts) == before
    assert not any(line in out for p in built() for r in p.requirements for line in r.text.split("\n"))


_EMPTY_REPORT = {"created": 0, "updated": 0, "unchanged": 0, "published": 0, "skipped_not_draft": [], "programs": []}


@pytest.mark.parametrize("flags, ending", [([], "rollback"), (["--dry-run"], "rollback"), (["--commit"], "commit")])
def test_only_commit_commits(monkeypatch, flags, ending):
    calls = []

    class Connection:
        def commit(self):
            calls.append("commit")

        def rollback(self):
            calls.append("rollback")

    def run(conn, programs, *, operator, publish):
        calls.append(operator)
        assert publish is False
        return _EMPTY_REPORT

    monkeypatch.setenv("DATABASE_URL", "postgresql://nowhere/none")
    monkeypatch.setattr(importer, "connect", lambda url: contextlib.nullcontext(Connection()))
    monkeypatch.setattr(importer, "run", run)
    importer.main(["--data-dir", str(FIXTURES), "--operator", "quien", *flags])
    assert calls == ["quien", ending]


@pytest.mark.parametrize("flags", [["--commit"], ["--commit", "--publish"]])
def test_publish_is_asked_for_and_without_it_the_command_says_so(monkeypatch, capsys, flags):
    asked = []

    class Connection:
        def commit(self):
            pass

    def run(conn, programs, *, operator, publish):
        asked.append(publish)
        return _EMPTY_REPORT

    monkeypatch.setenv("DATABASE_URL", "postgresql://nowhere/none")
    monkeypatch.setattr(importer, "connect", lambda url: contextlib.nullcontext(Connection()))
    monkeypatch.setattr(importer, "run", run)
    importer.main(["--data-dir", str(FIXTURES), *flags])
    out = capsys.readouterr().out
    assert asked == ["--publish" in flags]
    assert ("Entran como BORRADOR: publicarlas lo decide el propietario." in out) == ("--publish" not in flags)


def test_commit_needs_a_database_and_excludes_the_rehearsal(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(SystemExit, match="Set DATABASE_URL"):
        importer.main(["--data-dir", str(FIXTURES), "--commit"])
    with pytest.raises(SystemExit):
        importer.main(["--data-dir", str(FIXTURES), "--commit", "--dry-run"])


@requires_db
def test_sql_out_writes_the_file_and_not_the_database(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    counts = "SELECT (SELECT count(*) FROM programs), (SELECT count(*) FROM audit_log)"
    before, path = _query(counts), tmp_path / "clases.sql"
    importer.main(["--data-dir", str(FIXTURES), "--sql-out", str(path)])
    out = capsys.readouterr().out
    assert "youth/lider-juvenil: created, 4 secciones, 6 requisitos, FREE 6, HONOR 0, PROGRAM 0" in out
    assert str(path) in out and " sentencias" in out
    assert "Lleva los textos del currículo: no lo guardes en un repositorio público." in out
    once = ("Aplícalo en UNA sola ejecución y en una sola sesión (por ejemplo, psql -v ON_ERROR_STOP=1 -f): una"
            " consola que confirma cada sentencia por separado anula el BEGIN y la guarda.")
    assert once in out.splitlines()
    assert once in " ".join(importer.__doc__.split())
    assert path.read_text(encoding="utf-8").startswith("BEGIN;\n")
    assert _query(counts) == before
    assert not any(line in out for p in built() for r in p.requirements for line in r.text.split("\n"))


@pytest.mark.parametrize("old", [None, "-- de otro día\n"])
def test_sql_out_writes_no_file_when_there_is_nothing_to_change(monkeypatch, capsys, tmp_path, old):
    path = tmp_path / "x.sql"
    if old:
        path.write_text(old, encoding="utf-8")
    class Connection:
        def rollback(self):
            pass

    monkeypatch.setenv("DATABASE_URL", "postgresql://nowhere/none")
    monkeypatch.setattr(importer, "connect", lambda url: contextlib.nullcontext(Connection()))
    monkeypatch.setattr(importer, "plan", lambda *args, **kwargs: importer.Plan([], _EMPTY_REPORT, []))
    importer.main(["--data-dir", str(FIXTURES), "--sql-out", str(path)])
    out = capsys.readouterr().out
    assert "no se ha escrito ningún archivo" in out
    assert (f"El archivo que ya había en {path} se ha dejado como estaba: NO es el plan actual." in out) == bool(old)
    assert (path.read_text(encoding="utf-8") if old else path.exists()) == (old or False)


def test_sql_out_checks_its_arguments_before_connecting(monkeypatch, tmp_path):
    def connect(url):
        raise AssertionError("no debía conectar")

    monkeypatch.setattr(importer, "connect", connect)
    monkeypatch.setenv("DATABASE_URL", "postgresql://nowhere/none")
    with pytest.raises(SystemExit, match="ERROR: .*repositorio"):
        importer.main(["--data-dir", str(FIXTURES), "--sql-out", str(BACKEND_DIR / "x.sql")])
    path = str(tmp_path / "x.sql")
    for other in ("--commit", "--dry-run"):
        with pytest.raises(SystemExit):
            importer.main(["--data-dir", str(FIXTURES), "--sql-out", path, other])
    monkeypatch.delenv("DATABASE_URL")
    with pytest.raises(SystemExit, match="Set DATABASE_URL"):
        importer.main(["--data-dir", str(FIXTURES), "--sql-out", path])
