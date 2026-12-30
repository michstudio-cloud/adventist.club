"""Clases de la Interamericana · la base de datos: la carga en borrador, en su sitio, y lo que informa
(migrations/import_iad_curriculum.py).

The source is the invented one of tests/data/iad_curriculum. Each test loads it with a prefix of its own
(slugs, codes, names and the honors it looks up), which the conftest cleanup removes.
"""

import contextlib
import uuid
from dataclasses import replace

import pytest

from tests.conftest import DB_AVAILABLE, TEST_DATABASE_URL, module_factory, requires_db
from tests.iad_helpers import FIXTURES, add_honor, built, connect, importer, load_drafts, program, seed_honors, snapshot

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


@pytest.mark.parametrize("flags, ending", [([], "rollback"), (["--dry-run"], "rollback"), (["--commit"], "commit")])
def test_only_commit_commits(monkeypatch, flags, ending):
    calls = []

    class Connection:
        def commit(self):
            calls.append("commit")

        def rollback(self):
            calls.append("rollback")

    def run(conn, programs, *, operator):
        calls.append(operator)
        return {"created": 0, "updated": 0, "unchanged": 0, "skipped_not_draft": [], "programs": []}

    monkeypatch.setenv("DATABASE_URL", "postgresql://nowhere/none")
    monkeypatch.setattr(importer, "connect", lambda url: contextlib.nullcontext(Connection()))
    monkeypatch.setattr(importer, "run", run)
    importer.main(["--data-dir", str(FIXTURES), "--operator", "quien", *flags])
    assert calls == ["quien", ending]


def test_commit_needs_a_database_and_excludes_the_rehearsal(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(SystemExit, match="Set DATABASE_URL"):
        importer.main(["--data-dir", str(FIXTURES), "--commit"])
    with pytest.raises(SystemExit):
        importer.main(["--data-dir", str(FIXTURES), "--commit", "--dry-run"])
