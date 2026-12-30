"""What the tests of migrations/import_iad_curriculum.py share: the importer, the invented source and, for
the ones that use the database, how it is loaded and read back."""

import importlib.util
import pathlib
import uuid

from tests.conftest import TEST_DATABASE_URL

BACKEND_DIR = pathlib.Path(__file__).resolve().parents[1]
FIXTURES = BACKEND_DIR / "tests" / "data" / "iad_curriculum"


def _load(name: str, path: pathlib.Path):
    """migrations/ is not a package: load the script by path."""
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


importer = _load("import_iad_curriculum", BACKEND_DIR / "migrations" / "import_iad_curriculum.py")


def built() -> list:
    """The programs of the invented source, as the importer composes them."""
    return importer.build(importer.load(FIXTURES))


def program(programs: list, slug: str):
    return next(p for p in programs if p.spec.slug == slug)


# ----------------------------------------------------------------------------
# Database. Everything is tagged with a prefix of the module's factory, whose cleanup removes it.
# ----------------------------------------------------------------------------
def connect():
    return importer.connect(TEST_DATABASE_URL)


def add_honor(prefix: str, slug: str, name: str, status: str = "PUBLISHED") -> uuid.UUID:
    """One honor of `pathfinders`, with its name and slug tagged."""
    with connect() as conn:
        return conn.execute(
            "INSERT INTO honors (ministry_id, name, slug, status)"
            " SELECT id, %s, %s, %s FROM ministries WHERE slug = 'pathfinders' RETURNING id",
            (f"{prefix} {name}", f"{prefix}-{slug}", status)).fetchone()[0]


def seed_honors(prefix: str) -> uuid.UUID:
    """The honors the invented source names: one written differently, whose id is returned, and two homonyms.
    «Faros antiguos» is left out on purpose."""
    linked = add_honor(prefix, "nudos", "NUDOS  de Fantasia")
    add_honor(prefix, "cometas-1", "Cometas de papel")
    add_honor(prefix, "cometas-2", "Cometas de papel")
    return linked


def load_drafts(factory, label: str, **kwargs) -> tuple[str, dict]:
    """Load the invented source with a prefix of its own and commit: (prefix, report)."""
    prefix = f"{factory.prefix}-{label}"
    with connect() as conn:
        report = importer.run(conn, built(), prefix=prefix, operator=factory.email("importer"), **kwargs)
        conn.commit()
    return prefix, report


_SNAPSHOT = (
    "SELECT 'program', p.slug, p.id, m.slug, p.kind, p.code, p.name, p.description, p.image_url, p.sort_order,"
    " p.authority, p.status, p.issuer_level, p.version, p.source, p.source_url, p.license"
    " FROM programs p JOIN ministries m ON m.id = p.ministry_id WHERE p.slug LIKE %s ORDER BY p.slug",
    "SELECT 'program_translation', p.slug, t.locale, t.name, t.description, t.source, t.source_url, t.license"
    " FROM program_translations t JOIN programs p ON p.id = t.program_id WHERE p.slug LIKE %s"
    " ORDER BY p.slug, t.locale",
    "SELECT 'section', p.slug, s.position, s.slug, s.name, t.locale, t.name FROM program_sections s"
    " JOIN programs p ON p.id = s.program_id LEFT JOIN program_section_translations t ON t.section_id = s.id"
    " WHERE p.slug LIKE %s ORDER BY p.slug, s.position, t.locale",
    "SELECT 'requirement', p.slug, r.position, r.label, s.slug, r.kind, r.evidence_required, h.slug, tp.slug,"
    " t.locale, t.description, t.source, t.source_url, t.license FROM program_requirements r"
    " JOIN programs p ON p.id = r.program_id JOIN program_sections s ON s.id = r.section_id"
    " LEFT JOIN honors h ON h.id = r.target_honor_id LEFT JOIN programs tp ON tp.id = r.target_program_id"
    " LEFT JOIN program_requirement_texts t ON t.requirement_id = r.id"
    " WHERE p.slug LIKE %s ORDER BY p.slug, r.position, t.locale",
)


def snapshot(prefix: str) -> list[tuple]:
    """What the catalogue says of the programs with this prefix. Rows are named by slug and label, targets
    included: the only id is the program's own (third value of the 'program' rows). No timestamps."""
    with connect() as conn:
        return [row for sql in _SNAPSHOT for row in conn.execute(sql, (f"{prefix}-%",)).fetchall()]
