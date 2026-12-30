"""Compose the classes of the Inter-American Division (Amigo … Guía with their advanced classes, Guía
Mayor, its two follow-ups and Líder Juvenil) as programs of the catalogue (012_programs.sql), in Spanish.

    pip install "psycopg[binary]"
    python import_iad_curriculum.py --data-dir CARPETA                             # sin base: solo valida
    DATABASE_URL=... python import_iad_curriculum.py --data-dir CARPETA            # simulacro: ROLLBACK
    DATABASE_URL=... python import_iad_curriculum.py --data-dir CARPETA --commit   # escribe (BORRADOR)
    ... --commit --publish                                                         # y publica los borradores
    DATABASE_URL=... python import_iad_curriculum.py --data-dir CARPETA --sql-out ARCHIVO [--publish]
    psql -v ON_ERROR_STOP=1 -f ARCHIVO                                             # otra persona lo aplica
    DATABASE_URL=... python import_iad_curriculum.py --data-dir CARPETA --check    # lo guardado contra la fuente

The texts are NOT in this repository, which is public: the folder with the JSON files is always given
by hand and has no default. Nothing is downloaded here.

Rules:
  * the folder must be exactly the one the table PROGRAMS was written for: a missing file, a new one or
    a level nobody mapped stops the run. The files of SKIPPED are known and not loaded;
  * errors name file, level and position, never the text of a requirement;
  * one requirement of the source is one requirement here; its options go below its text, one per line:
    «a. …» for the first level, 4 spaces for the second and 6 for the third, without letters. No word of
    the source is changed;
  * label: the numeral of the section and the number of the requirement in it («II.3»); without a numeral,
    the position of the section in the source («3.2»); in the seminars, always «S» and that position («S1.1»);
  * a section without requirements is not written; the labels of the others do not move;
  * an advanced class begins with a requirement of our own, «Base», that asks for its basic class;
  * a PROGRAM requirement of the source points at a program only when PROGRAM_LINKS says so;
  * an honor may be linked only when the source asks for it as an honor, names a single one and wants one;
    it is linked when exactly one PUBLISHED honor of `pathfinders` has that name (without case or accents),
    whatever ministry the program is of. The report lists the ones that were not linked, and why;
  * everything else is FREE, hours included: nobody can sign an HOURS requirement;
  * by (ministry, slug): the latest version is rewritten in place while it is a DRAFT, keeping its id, code
    and image, and only when what would be written changed or another importer wrote it since (content
    hash in audit_log, action PROGRAM_IMPORT). A PUBLISHED or ARCHIVED program is never touched;
  * --publish publishes every program of the table that is a DRAFT after the load, changed or not, with
    the checks of the publish route. If one of them fails, nothing is written;
  * --sql-out writes the same change as one transaction in a SQL file, and nothing in the database it is
    computed on. The file refuses to run where the programs or their targets are no longer as they were
    there. It carries the texts, so it cannot be written inside a copy of this repository. Aplícalo en UNA
    sola ejecución y en una sola sesión (por ejemplo, psql -v ON_ERROR_STOP=1 -f): una consola que confirma
    cada sentencia por separado anula el BEGIN y la guarda.
  * --check only reads: it compares what the database holds with what the source says, whatever the status
    of the programs, and lists what differs by slug, label and hash, never by text. Exit code 1 if anything does.
    Not compared: whether a requirement is linked to an honor and to which one (it depends on the honor
    catalogue), nor the code and the image of a program. See check().
"""
# No `from __future__ import annotations` here: with it, @dataclass needs the module in sys.modules, and
# the tests load this script by path.
import argparse
import hashlib
import json
import os
import pathlib
import re
import sys
import unicodedata
import uuid
from dataclasses import dataclass
from typing import NamedTuple

IMPORTER = "import_iad_curriculum"
AUDIT_ACTION = "PROGRAM_IMPORT"
AUTHORITY = "IAD"
SOURCE = "mundoja.org"
LICENSE = "© GC Youth Ministries, permiso pendiente"
LOCALE = "es"
HONOR_MINISTRY = "pathfinders"
BASE_LABEL = "Base"
BASE_SOURCE = "adventist.club"

MAX_LABEL = 12
MAX_SECTION_NAME = 180
MAX_SECTION_SLUG = 80
MAX_OPTION_DEPTH = 3
MAX_OPTIONS = 26  # one letter each

APPLY_ONCE = ("Aplícalo en UNA sola ejecución y en una sola sesión (por ejemplo, psql -v ON_ERROR_STOP=1 -f): una"
              " consola que confirma cada sentencia por separado anula el BEGIN y la guarda.")


class ImportError_(Exception):
    """Loud failure: nothing is written when the source does not make sense."""


@dataclass(frozen=True)
class Spec:
    """One program: which levels of which file it is made of, and what the source does not say of it."""
    file: str
    levels: tuple[str, ...]
    ministry: str
    slug: str
    kind: str
    issuer_level: str
    sort_order: int
    name: str
    code: str  # only for a program that does not exist yet
    base: str | None = None  # slug of the basic class


@dataclass(frozen=True)
class Requirement:
    position: int  # 1..N in the program
    label: str
    text: str  # as it is stored: see describe()
    app_kind: str
    honors: tuple[str, ...]
    single: bool  # asks for one thing, with nothing to choose
    program_slug: str | None  # target of a PROGRAM requirement
    source: str
    source_url: str | None
    license: str | None


@dataclass(frozen=True)
class Section:
    slug: str
    name: str
    requirements: tuple[Requirement, ...]


@dataclass(frozen=True)
class Program:
    spec: Spec
    description: str | None
    source_url: str
    sections: tuple[Section, ...]

    @property
    def requirements(self) -> tuple[Requirement, ...]:
        return tuple(r for section in self.sections for r in section.requirements)


BASIC, ADVANCED, SEMINARS = "BASIC", "ADVANCED", "SEMINARS"
_CLASS = ("pathfinders", "CLASS", "CLUB")
_GUIDE = ("master-guides", "CURRICULUM", "ASSOCIATION")
_YOUTH = ("youth", "CURRICULUM", "ASSOCIATION")


def _spec(file: str, levels: tuple[str, ...], group: tuple[str, str, str], slug: str, sort_order: int, name: str,
          code: str, base: str | None = None) -> Spec:
    ministry, kind, issuer_level = group
    return Spec(file, levels, ministry, slug, kind, issuer_level, sort_order, name, code, base)


# A basic class goes before the programs that ask for it.
PROGRAMS: tuple[Spec, ...] = (
    _spec("pathfinders--amigo", (BASIC,), _CLASS, "amigo", 1, "Amigo", "AMIGO"),
    _spec("pathfinders--companero", (BASIC,), _CLASS, "companero", 2, "Compañero", "COMPANERO"),
    _spec("pathfinders--explorador", (BASIC,), _CLASS, "explorador", 3, "Explorador", "EXPLORADOR"),
    _spec("pathfinders--orientador", (BASIC,), _CLASS, "orientador", 4, "Orientador", "ORIENTADOR"),
    _spec("pathfinders--viajero", (BASIC,), _CLASS, "viajero", 5, "Viajero", "VIAJERO"),
    _spec("pathfinders--guia", (BASIC,), _CLASS, "guia", 6, "Guía", "GUIA"),
    _spec("pathfinders--amigo", (ADVANCED,), _CLASS, "amigo-de-la-naturaleza", 11, "Amigo de la Naturaleza",
          "AMIGO-AV", "amigo"),
    _spec("pathfinders--companero", (ADVANCED,), _CLASS, "companero-de-excursionismo", 12,
          "Compañero de Excursionismo", "COMPANERO-AV", "companero"),
    _spec("pathfinders--explorador", (ADVANCED,), _CLASS, "explorador-de-campo-y-bosque", 13,
          "Explorador de Campo y Bosque", "EXPLORADOR-AV", "explorador"),
    _spec("pathfinders--orientador", (ADVANCED,), _CLASS, "orientador-de-nuevas-fronteras", 14,
          "Orientador de Nuevas Fronteras", "ORIENTADOR-AV", "orientador"),
    _spec("pathfinders--viajero", (ADVANCED,), _CLASS, "viajero-al-aire-libre", 15, "Viajero al Aire Libre",
          "VIAJERO-AV", "viajero"),
    _spec("pathfinders--guia", (ADVANCED,), _CLASS, "guia-de-vida-primitiva", 16, "Guía de Vida Primitiva",
          "GUIA-AV", "guia"),
    _spec("master-guides--guia-mayor", (BASIC,), _GUIDE, "guia-mayor", 1, "Guía Mayor", "GUIA-MAYOR"),
    _spec("master-guides--guia-mayor-avanzado", (BASIC,), _GUIDE, "guia-mayor-avanzado", 2, "Guía Mayor Avanzado",
          "GUIA-MAYOR-AV"),
    _spec("master-guides--guia-mayor-instructor", (BASIC,), _GUIDE, "guia-mayor-instructor", 3,
          "Guía Mayor Instructor", "GUIA-MAYOR-IN"),
    _spec("youth-leader--lider-juvenil", (BASIC, SEMINARS), _YOUTH, "lider-juvenil", 1, "Líder Juvenil",
          "LIDER-JUVENIL"),
)

_PUBLISHED = "ya publicadas, de la misma fuente"
SKIPPED: dict[str, str] = {
    "adventurers--abejas-industriosas": _PUBLISHED,
    "adventurers--aves-madrugadoras": _PUBLISHED,
    "adventurers--constructor": _PUBLISHED,
    "adventurers--corderitos": _PUBLISHED,
    "adventurers--manos-ayudadoras": _PUBLISHED,
    "adventurers--rayos-de-sol": _PUBLISHED,
    "master-guides--emc": "ya cargadas como certificaciones EMC, con más detalle",
    "ambassadors--embajadores": "la fuente no trae requisitos",
}

# (program, level, position of the section, position of the requirement in it) -> the program it asks for.
PROGRAM_LINKS: dict[tuple[str, str, int, int], str] = {
    ("guia-mayor-avanzado", BASIC, 1, 2): "guia-mayor",
}


# ----------------------------------------------------------------------------
# The source: reading and validation
# ----------------------------------------------------------------------------
def load(data_dir: pathlib.Path) -> dict[str, dict]:
    """The files of the folder, by stem. Anything the table was not written for stops the run."""
    data_dir = pathlib.Path(data_dir)
    if not data_dir.is_dir():
        raise ImportError_(f"no existe la carpeta {data_dir}")
    used = {spec.file for spec in PROGRAMS}
    known = used | set(SKIPPED)
    found = {path.stem for path in data_dir.glob("*.json")}
    if missing := sorted(known - found):
        raise ImportError_("faltan archivos en la carpeta: " + ", ".join(missing))
    if extra := sorted(found - known):
        raise ImportError_("hay archivos que la tabla no conoce: " + ", ".join(extra))
    data = {stem: _read(data_dir / f"{stem}.json") for stem in sorted(known)}
    for stem in sorted(used):
        _check_levels(stem, data[stem])
    for spec in PROGRAMS:
        _check_program(spec, data[spec.file])
    return data


def _read(path: pathlib.Path) -> dict:
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:  # bad JSON or bad UTF-8; `from None`: those exceptions carry the content
        raise ImportError_(f"{path.stem}: no es un JSON válido") from None
    if not isinstance(content, dict) or not isinstance(content.get("levels"), list):
        raise ImportError_(f"{path.stem}: 'levels' debe ser una lista")
    if not str(content.get("source_url")).startswith("https://"):
        raise ImportError_(f"{path.stem}: 'source_url' debe empezar por https://")
    return content


def _check_levels(stem: str, content: dict) -> None:
    wanted = [level for spec in PROGRAMS if spec.file == stem for level in spec.levels]
    found = [level.get("level") if isinstance(level, dict) else None for level in content["levels"]]
    for level in found:
        if level not in wanted:
            raise ImportError_(f"{stem}: el nivel {level} no está en la tabla")
    for level in wanted:
        if found.count(level) != 1:
            raise ImportError_(f"{stem}: el nivel {level} debe aparecer una vez y aparece {found.count(level)}")


def _check_program(spec: Spec, content: dict) -> None:
    labels = set()
    links = {key[1:] for key in PROGRAM_LINKS if key[0] == spec.slug}
    for level in _levels_of(spec, content):
        where = f"{spec.file} {level['level']}"
        intro = level.get("intro")
        if intro is not None and not isinstance(intro, str):
            raise ImportError_(f"{where}: 'intro' debe ser un texto o null")
        for section in _numbered(level.get("sections"), f"{where}: las secciones"):
            in_section = f"{where}, sección {section['position']}"
            _check_text(section.get("name"), f"{in_section}: el nombre")
            if len(section["name"]) > MAX_SECTION_NAME:
                raise ImportError_(f"{in_section}: el nombre pasa de {MAX_SECTION_NAME} caracteres")
            if not _slugify(section["name"]):
                raise ImportError_(f"{in_section}: del nombre no sale un slug")
            numeral = section.get("numeral")
            if numeral is not None and (not isinstance(numeral, str) or not numeral or numeral != numeral.strip()):
                raise ImportError_(f"{in_section}: 'numeral' debe ser null o un texto sin espacios alrededor")
            for requirement in _numbered(section.get("requirements"), f"{in_section}: los requisitos"):
                in_requirement = f"{in_section}, requisito {requirement['position']}"
                _check_requirement(requirement, in_requirement)
                label = _label(level["level"], section, requirement)
                if len(label) > MAX_LABEL:
                    raise ImportError_(f"{in_requirement}: el rótulo {label} pasa de {MAX_LABEL} caracteres")
                if label in labels:
                    raise ImportError_(f"{in_requirement}: el rótulo {label} se repite en el programa")
                labels.add(label)
                key = (level["level"], section["position"], requirement["position"])
                if key in links:
                    if requirement.get("app_kind") != "PROGRAM":
                        raise ImportError_(f"{in_requirement}: debía ser PROGRAM, porque apunta a un programa")
                    links.remove(key)
    for level_name, section_position, position in sorted(links):
        raise ImportError_(f"{spec.file} {level_name}, sección {section_position}, requisito {position}:"
                           " no existe, y debía apuntar a un programa")
    if not labels:
        raise ImportError_(f"{spec.file} {'/'.join(spec.levels)}: no trae requisitos")


def _numbered(items, what: str) -> list[dict]:
    """The items, once their positions are known to be 1..N in order."""
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise ImportError_(f"{what} deben ser una lista")
    if [item.get("position") for item in items] != list(range(1, len(items) + 1)):
        raise ImportError_(f"{what} deben ir de 1 a N sin huecos, en orden")
    return items


def _check_text(value, what: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ImportError_(f"{what} está vacío")
    if value != value.strip():
        raise ImportError_(f"{what} empieza o termina con espacios")
    if len(value.splitlines()) > 1:
        raise ImportError_(f"{what} tiene un salto de línea")


def _check_requirement(requirement: dict, where: str) -> None:
    _check_text(requirement.get("text"), f"{where}: el texto")
    if not requirement.get("app_kind"):
        raise ImportError_(f"{where}: falta 'app_kind'")
    honors, quantity = requirement.get("honors"), requirement.get("quantity")
    if honors is not None and not isinstance(honors, list):
        raise ImportError_(f"{where}: 'honors' debe ser una lista o null")
    for name in honors or []:
        _check_text(name, f"{where}: el nombre de una especialidad")
    if quantity is not None and not isinstance(quantity, dict):
        raise ImportError_(f"{where}: 'quantity' debe ser un objeto o null")
    _check_options(requirement, where, depth=1)
    if len(requirement.get("options") or []) > MAX_OPTIONS:
        raise ImportError_(f"{where}: más de {MAX_OPTIONS} incisos")


def _check_options(item: dict, where: str, depth: int) -> None:
    options = item.get("options")
    if options is None:
        return
    if not isinstance(options, list) or not all(isinstance(option, dict) for option in options):
        raise ImportError_(f"{where}: los incisos deben ser una lista de objetos o null")
    for option in options:
        if depth > MAX_OPTION_DEPTH:
            raise ImportError_(f"{where}: incisos de más de {MAX_OPTION_DEPTH} niveles")
        _check_text(option.get("text"), f"{where}: el texto de un inciso")
        _check_options(option, where, depth + 1)


# ----------------------------------------------------------------------------
# From the source to what is stored
# ----------------------------------------------------------------------------
def build(data: dict[str, dict]) -> list[Program]:
    """The programs of the table, in its order, from what load() returned."""
    names = {spec.slug: spec.name for spec in PROGRAMS}
    return [_build_program(spec, data[spec.file], names) for spec in PROGRAMS]


def _build_program(spec: Spec, content: dict, names: dict[str, str]) -> Program:
    levels = _levels_of(spec, content)
    sections, slugs, position = [], set(), 0
    for level in levels:
        for section in level["sections"]:
            if not section["requirements"]:
                continue
            requirements = []
            if spec.base and not sections:
                position += 1
                requirements.append(Requirement(
                    position=position, label=BASE_LABEL, text=f"Haber completado la clase de {names[spec.base]}.",
                    app_kind="PROGRAM", honors=(), single=True, program_slug=spec.base, source=BASE_SOURCE,
                    source_url=None, license=None))
            for requirement in section["requirements"]:
                position += 1
                link = (spec.slug, level["level"], section["position"], requirement["position"])
                requirements.append(Requirement(
                    position=position, label=_label(level["level"], section, requirement),
                    text=describe(requirement), app_kind=requirement["app_kind"],
                    honors=tuple(requirement.get("honors") or ()), single=_is_single(requirement),
                    program_slug=PROGRAM_LINKS.get(link), source=SOURCE, source_url=content["source_url"],
                    license=LICENSE))
            slug = _unique_slug(section["name"], slugs)
            slugs.add(slug)
            sections.append(Section(slug, section["name"], tuple(requirements)))
    intros = [level["intro"] for level in levels if level.get("intro")]
    return Program(spec, "\n\n".join(intros) or None, content["source_url"], tuple(sections))


def _levels_of(spec: Spec, content: dict) -> list[dict]:
    by_name = {level["level"]: level for level in content["levels"]}
    return [by_name[name] for name in spec.levels]


def _label(level: str, section: dict, requirement: dict) -> str:
    if level == SEMINARS:
        prefix = f"S{section['position']}"
    else:
        prefix = section.get("numeral") or section["position"]
    return f"{prefix}.{requirement['position']}"


def describe(requirement: dict) -> str:
    """The stored text: the requirement and, below it, its options, one per line. The web turns the
    unindented «a. …» lines into answer fields; the nested ones are read as part of theirs."""
    lines = [requirement["text"]]
    for index, option in enumerate(requirement.get("options") or []):
        lines.append(f"{chr(ord('a') + index)}. {option['text']}")
        for nested in option.get("options") or []:
            lines.append(" " * 4 + nested["text"])
            lines.extend(" " * 6 + deepest["text"] for deepest in nested.get("options") or [])
    return "\n".join(lines)


def _is_single(requirement: dict) -> bool:
    quantity = requirement.get("quantity")
    return (quantity is None or quantity.get("amount") == 1) and requirement.get("choose") is None


def _slugify(name: str) -> str:
    plain = "".join(c for c in unicodedata.normalize("NFKD", name) if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")[:MAX_SECTION_SLUG].rstrip("-")


def _unique_slug(name: str, taken: set[str]) -> str:
    slug = candidate = _slugify(name)
    number = 1
    while candidate in taken:
        number += 1
        suffix = f"-{number}"
        candidate = slug[:MAX_SECTION_SLUG - len(suffix)].rstrip("-") + suffix
    return candidate


def honor_candidate(requirement: Requirement) -> tuple[str | None, str | None]:
    """(the honor this requirement may be linked to, None) or (None, why it may not; None if it names none)."""
    if not requirement.honors:
        return None, None
    if requirement.app_kind != "HONOR":
        return None, "la fuente no lo pide como especialidad"
    if len(requirement.honors) > 1:
        return None, "nombra varias especialidades"
    if not requirement.single:
        return None, "pide más de una, o una a elegir"
    return requirement.honors[0], None


# ----------------------------------------------------------------------------
# Database: plan() reads and decides, run() writes
# ----------------------------------------------------------------------------
KINDS = ("FREE", "HONOR", "PROGRAM")


class Statement(NamedTuple):
    """Always executed with its params: `%%` is a literal %."""
    sql: str
    params: tuple


@dataclass
class Plan:
    statements: list[Statement]
    report: dict
    # One per program, in order: ministry_id, ministry, slug, id, status and updated_at (as the database had
    # them, None if it did not exist), action, targets {"honors": ids, "programs": ids} and writes (whether it
    # has statements).
    found: list[dict]


def connect(url: str):
    import psycopg

    return psycopg.connect(url.replace("postgresql+asyncpg://", "postgresql://"))


def normalise(name: str) -> str:
    """To compare names of honors: no case, no accents, single spaces."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", name) if not unicodedata.combining(c))
    return " ".join(plain.casefold().split())


def _md5_id(text: str) -> uuid.UUID:
    return uuid.UUID(hashlib.md5(text.encode()).hexdigest())


def section_id(program_id, slug) -> uuid.UUID:
    return _md5_id(f"{program_id}:section:{slug}")


def requirement_id(program_id, position) -> uuid.UUID:
    return _md5_id(f"{program_id}:requirement:{position}")


def _tag(prefix: str, value: str, sep: str = "-") -> str:
    return f"{prefix}{sep}{value}" if prefix else value


def plan(conn, programs: list[Program], *, operator: str | None = None, prefix: str = "",
         publish: bool = False) -> Plan:
    """What has to be written for the database to have these programs. It only reads.
    `prefix` exists for the tests: it tags the slugs, codes and names of the programs and the names of the
    honors that are looked up, so the test cleanup removes what they create."""
    operator = operator or IMPORTER
    result = Plan([], {"created": 0, "updated": 0, "unchanged": 0, "published": 0, "skipped_not_draft": [],
                       "programs": []}, [])
    program_ids = {}  # by slug of the table: a basic class goes before the programs that ask for it
    published = set()  # ids of the programs that are, or will be at this point of the run, PUBLISHED
    with conn.cursor() as cur:
        ministries = _ministries(cur, {p.spec.ministry for p in programs} | {HONOR_MINISTRY})
        honors = _honors(cur, ministries[HONOR_MINISTRY])
        for program in programs:
            before = len(result.statements)
            spec, slug = program.spec, _tag(prefix, program.spec.slug)
            ministry_id = ministries[spec.ministry]
            content, not_linked = _content(program, slug, honors, program_ids, prefix)
            digest = hashlib.sha256(
                json.dumps(content, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()
            stored_id, status, updated_at = _stored(cur, ministry_id, slug)
            program_id = program_ids[spec.slug] = stored_id or uuid.uuid4()
            if stored_id is None:
                action = "created"
            elif status != "DRAFT":
                action = "skipped"
            else:
                action = "unchanged" if _last_import(cur, stored_id) == (IMPORTER, digest) else "updated"

            if action == "created":
                code = _tag(prefix, spec.code)
                _check_code_is_free(cur, ministry_id, slug, code)
                result.statements.append(_insert_program(program_id, ministry_id, code, content))
            elif action == "updated":
                result.statements.extend(_rewrite_program(program_id, content))
            if action in ("created", "updated"):
                result.statements.extend(_insert_content(program_id, content))
                result.statements.append(_audit(program_id, action, operator, spec.ministry, slug, digest,
                                                len(program.requirements)))
            if action == "skipped":
                result.report["skipped_not_draft"].append(f"{slug} ({status})")
            else:
                result.report[action] += 1

            rows = [row for section in content["sections"] for row in section["requirements"]]
            if publish and action != "skipped":  # what is not skipped is a DRAFT after the load
                _check_publishable(slug, rows, published)
                result.statements.extend(_publish(program_id, operator, spec.ministry, slug, len(rows)))
                result.report["published"] += 1
                published.add(program_id)
            elif status == "PUBLISHED":
                published.add(program_id)
            result.report["programs"].append({
                "ministry": spec.ministry, "slug": slug, "action": action, "sections": len(program.sections),
                "requirements": len(rows), "kinds": {kind: sum(r["kind"] == kind for r in rows) for kind in KINDS},
                "honors_not_linked": not_linked})
            result.found.append({
                "ministry_id": ministry_id, "ministry": spec.ministry, "slug": slug, "id": stored_id,
                "status": status, "updated_at": updated_at, "action": action,
                "writes": len(result.statements) > before,
                "targets": {"honors": {r["target_honor_id"] for r in rows if r["target_honor_id"]},
                            "programs": {r["target_program_id"] for r in rows if r["target_program_id"]}}})
    return result


def run(conn, programs: list[Program], *, operator: str | None = None, prefix: str = "",
        publish: bool = False) -> dict:
    """Write the plan inside the caller's transaction (the caller commits or rolls back). First, the guard of
    the SQL file: somebody may have changed the programs since plan() read them."""
    import psycopg

    planned = plan(conn, programs, operator=operator, prefix=prefix, publish=publish)
    if not planned.statements:
        return planned.report
    guard = _guard(planned.found)
    try:
        psycopg.ClientCursor(conn).execute(guard.sql, guard.params)  # a DO block takes no params from the server
    except psycopg.errors.RaiseException:
        raise ImportError_("la base cambió desde que se leyó y no se ha escrito nada:"
                           " vuelve a correr el importador") from None
    with conn.cursor() as cur:
        for statement in planned.statements:
            cur.execute(statement.sql, statement.params)
    return planned.report


def _ministries(cur, slugs: set[str]) -> dict[str, uuid.UUID]:
    cur.execute("SELECT slug, id FROM ministries WHERE slug = ANY(%s)", (sorted(slugs),))
    ids = dict(cur.fetchall())
    if missing := sorted(slugs - set(ids)):
        raise ImportError_("no existen los ministerios: " + ", ".join(missing))
    return ids


def _honors(cur, ministry_id) -> dict[str, list[tuple[uuid.UUID, str]]]:
    """(id, status) of every honor of the ministry, by normalised name."""
    honors: dict[str, list[tuple[uuid.UUID, str]]] = {}
    cur.execute("SELECT name, id, status FROM honors WHERE ministry_id = %s", (ministry_id,))
    for name, honor_id, status in cur.fetchall():
        honors.setdefault(normalise(name), []).append((honor_id, status))
    return honors


def _versions(slug: str) -> str:
    """The regular expression of the slugs of the versions after the first: `slug-vN`."""
    return "^" + re.escape(slug) + "-v[0-9]+$"


def _stored(cur, ministry_id, slug: str) -> tuple:
    """(id, status, updated_at) of the latest version of the program: `slug` or `slug-vN`."""
    cur.execute("SELECT id, status, updated_at FROM programs WHERE ministry_id = %s AND (slug = %s OR slug ~ %s)"
                " ORDER BY version DESC LIMIT 1", (ministry_id, slug, _versions(slug)))
    return cur.fetchone() or (None, None, None)


def _check_code_is_free(cur, ministry_id, slug: str, code: str) -> None:
    """A code is unique in its ministry: the program could not be created."""
    cur.execute("SELECT slug FROM programs WHERE ministry_id = %s AND code = %s", (ministry_id, code))
    if holder := cur.fetchone():
        raise ImportError_(f"{slug}: no se puede crear, el código {code} ya lo tiene {holder[0]}")


def _last_import(cur, program_id) -> tuple | None:
    """(importer, content hash) of the last import of the program, whoever made it."""
    cur.execute("SELECT metadata_json->>'importer', metadata_json->>'content_hash' FROM audit_log"
                " WHERE action = %s AND entity_type = 'PROGRAM' AND entity_id = %s"
                " ORDER BY created_at DESC LIMIT 1", (AUDIT_ACTION, str(program_id)))
    return cur.fetchone()


def _find_honor(requirement: Requirement, honors: dict, prefix: str) -> tuple[uuid.UUID | None, str | None]:
    """(id of the honor it is linked to, None) or (None, why it is not; None if it names none)."""
    name, reason = honor_candidate(requirement)
    if name is None:
        return None, reason
    same_name = honors.get(normalise(_tag(prefix, name, " ")), [])
    published = [honor_id for honor_id, status in same_name if status == "PUBLISHED"]
    if len(published) == 1:
        return published[0], None
    if published:
        return None, f"hay {len(published)} publicadas con ese nombre"
    return None, "no está publicada" if same_name else "no está en el catálogo"


def _content(program: Program, slug: str, honors: dict, program_ids: dict, prefix: str) -> tuple[dict, list[dict]]:
    """(what is written of a program, the honors it names and does not link). The first is what the hash is
    made of, so it has everything but the code, the image and the ids of the program's own rows."""
    spec, sections, not_linked = program.spec, [], []
    for section in program.sections:
        rows = []
        for requirement in section.requirements:
            honor_id, reason = _find_honor(requirement, honors, prefix)
            if requirement.program_slug:
                kind, honor_id = "PROGRAM", None
            else:
                kind = "HONOR" if honor_id else "FREE"
            if requirement.honors and kind != "HONOR":
                not_linked.append({"label": requirement.label, "honors": list(requirement.honors), "reason": reason})
            rows.append({
                "position": requirement.position, "label": requirement.label, "kind": kind,
                "evidence_required": kind != "FREE", "target_honor_id": honor_id,
                "target_program_id": program_ids[requirement.program_slug] if kind == "PROGRAM" else None,
                "text": requirement.text, "source": requirement.source, "source_url": requirement.source_url,
                "license": requirement.license})
        sections.append({"slug": section.slug, "name": section.name, "requirements": rows})
    return {
        "ministry": spec.ministry, "slug": slug, "kind": spec.kind, "name": _tag(prefix, spec.name, " "),
        "description": program.description, "sort_order": spec.sort_order, "authority": AUTHORITY,
        "issuer_level": spec.issuer_level, "source": SOURCE, "source_url": program.source_url, "license": LICENSE,
        "locale": LOCALE, "sections": sections}, not_linked


def _check_publishable(slug: str, rows: list[dict], published: set) -> None:
    """The checks of app/services/programs.py::publish, on what the program will have after the load. Its
    target honors need none here: _find_honor links only PUBLISHED ones.
    The route judges the stored rows and this the content that this run composes. They are the same because
    nothing but an importer writes the content of a program, and the PROGRAM_IMPORT of any other importer
    forces a rewrite here."""
    if not rows:
        raise ImportError_(f"{slug}: no se puede publicar: no tiene requisitos")
    for row in rows:
        if row["target_program_id"] and row["target_program_id"] not in published:
            raise ImportError_(f"{slug}: no se puede publicar: {row['label']}:"
                               " el programa de destino no está publicado")


# The columns of `programs` that every write sets.
_PROGRAM_FIELDS = ("kind", "name", "description", "sort_order", "authority", "issuer_level", "source", "source_url",
                   "license")


def _insert_program(program_id, ministry_id, code: str, content: dict) -> Statement:
    return Statement(
        f"INSERT INTO programs (id, ministry_id, slug, code, status, version, {', '.join(_PROGRAM_FIELDS)})"
        f" VALUES (%s, %s, %s, %s, 'DRAFT', 1, {', '.join(['%s'] * len(_PROGRAM_FIELDS))})",
        (program_id, ministry_id, content["slug"], code, *(content[field] for field in _PROGRAM_FIELDS)))


def _rewrite_program(program_id, content: dict) -> list[Statement]:
    """A DRAFT was never enrolled in: its content is deleted (requirements and texts cascade from the
    sections) and written again."""
    return [
        Statement("DELETE FROM program_sections WHERE program_id = %s", (program_id,)),
        Statement("DELETE FROM program_translations WHERE program_id = %s", (program_id,)),
        Statement(f"UPDATE programs SET {', '.join(f'{field} = %s' for field in _PROGRAM_FIELDS)}, updated_at = now()"
                  " WHERE id = %s", (*(content[field] for field in _PROGRAM_FIELDS), program_id)),
    ]


def _insert_content(program_id, content: dict) -> list[Statement]:
    statements = [Statement(
        "INSERT INTO program_translations (program_id, locale, name, description, source, source_url, license)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (program_id, content["locale"], content["name"], content["description"], content["source"],
         content["source_url"], content["license"]))]
    for position, section in enumerate(content["sections"], start=1):
        in_section = section_id(program_id, section["slug"])
        statements.append(Statement(
            "INSERT INTO program_sections (id, program_id, position, slug, name) VALUES (%s, %s, %s, %s, %s)",
            (in_section, program_id, position, section["slug"], section["name"])))
        statements.append(Statement(
            "INSERT INTO program_section_translations (section_id, locale, name) VALUES (%s, %s, %s)",
            (in_section, content["locale"], section["name"])))
        for row in section["requirements"]:
            row_id = requirement_id(program_id, row["position"])
            statements.append(Statement(
                "INSERT INTO program_requirements (id, program_id, section_id, position, label, kind,"
                " evidence_required, target_honor_id, target_program_id) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (row_id, program_id, in_section, row["position"], row["label"], row["kind"],
                 row["evidence_required"], row["target_honor_id"], row["target_program_id"])))
            statements.append(Statement(
                "INSERT INTO program_requirement_texts (requirement_id, locale, description, source, source_url,"
                " license) VALUES (%s, %s, %s, %s, %s, %s)",
                (row_id, content["locale"], row["text"], row["source"], row["source_url"], row["license"])))
    return statements


def _audit(program_id, action: str, operator: str, ministry: str, slug: str, digest: str,
           requirements: int) -> Statement:
    return Statement(
        "INSERT INTO audit_log (action, entity_type, entity_id, user_email, details, metadata_json)"
        " VALUES (%s, 'PROGRAM', %s, %s, %s, %s::jsonb)",
        (AUDIT_ACTION, str(program_id), operator, f"{action}: {ministry}/{slug} ({IMPORTER})",
         json.dumps({"importer": IMPORTER, "slug": slug, "content_hash": digest, "requirements": requirements})))


def _publish(program_id, operator: str, ministry: str, slug: str, requirements: int) -> list[Statement]:
    """What the publish route writes. Slug, version and authority of the audit row are the stored ones."""
    return [
        Statement("UPDATE programs SET status = 'PUBLISHED', published_at = now(), updated_at = now() WHERE id = %s",
                  (program_id,)),
        Statement(
            "INSERT INTO audit_log (action, entity_type, entity_id, user_email, details, metadata_json)"
            " SELECT 'PROGRAM_PUBLISH', 'PROGRAM', %s, %s, %s, jsonb_build_object('importer', %s::text,"
            " 'slug', slug, 'version', version, 'authority', authority, 'requirements', %s::int)"
            " FROM programs WHERE id = %s",
            (str(program_id), operator, f"published: {ministry}/{slug} ({IMPORTER})", IMPORTER, requirements,
             program_id)),
    ]


# ----------------------------------------------------------------------------
# The same change as a SQL file
# ----------------------------------------------------------------------------
# Rendered with the params of _guard(). It locks the rows it finds, which stay as they are until the file ends. A row
# lock does not cover what is not there: a new version, or a program it found missing, can still be inserted before
# COMMIT. Only one with a slug the file also inserts hits the unique index, which undoes the whole file.
_GUARD = """DO $guarda$
DECLARE
  esperado record;
  hallado record;
BEGIN
  FOR esperado IN
    SELECT * FROM unnest(%s::uuid[], %s::text[], %s::text[], %s::uuid[], %s::text[], %s::timestamptz[])
      AS e(ministry_id, slug, versiones, id, status, updated_at)
  LOOP
    SELECT p.id, p.status, p.updated_at INTO hallado FROM programs p
      WHERE p.ministry_id = esperado.ministry_id AND (p.slug = esperado.slug OR p.slug ~ esperado.versiones)
      ORDER BY p.version DESC LIMIT 1 FOR UPDATE;
    IF (hallado.id, hallado.status, hallado.updated_at)
       IS DISTINCT FROM (esperado.id, esperado.status, esperado.updated_at) THEN
      RAISE EXCEPTION 'El programa %% cambió después de calcular este archivo. No se ha escrito nada: hay que'
        ' volver a generarlo.', esperado.slug;
    END IF;
  END LOOP;
  FOR esperado IN SELECT * FROM unnest(%s::uuid[], %s::text[], %s::text[]) AS e(id, slug, status) LOOP
    PERFORM 1 FROM programs p WHERE p.id = esperado.id AND p.status = esperado.status FOR SHARE;
    IF NOT FOUND THEN
      RAISE EXCEPTION 'El programa %%, al que apunta otro, cambió después de calcular este archivo. No se ha'
        ' escrito nada: hay que volver a generarlo.', esperado.slug;
    END IF;
  END LOOP;
  FOR esperado IN SELECT * FROM unnest(%s::uuid[]) AS e(id) LOOP
    PERFORM 1 FROM honors h WHERE h.id = esperado.id AND h.status = 'PUBLISHED' FOR SHARE;
    IF NOT FOUND THEN
      RAISE EXCEPTION 'La especialidad %% ya no está publicada. No se ha escrito nada: hay que volver a generar'
        ' este archivo.', esperado.id;
    END IF;
  END LOOP;
END
$guarda$"""


def _guard(found: list[dict]) -> Statement:
    """It raises when the database is not as plan() found it: the programs the plan writes, the ones they
    point at and it does not write, and their honors. The targets of the others are not looked at."""
    written = [f for f in found if f["writes"]]
    honors = set().union(*(f["targets"]["honors"] for f in written))
    programs = set().union(*(f["targets"]["programs"] for f in written))
    others = [f for f in found if not f["writes"] and f["id"] in programs]
    return Statement(_GUARD, (
        [f["ministry_id"] for f in written], [f["slug"] for f in written], [_versions(f["slug"]) for f in written],
        [f["id"] for f in written], [f["status"] for f in written], [f["updated_at"] for f in written],
        [f["id"] for f in others], [f["slug"] for f in others], [f["status"] for f in others],
        sorted(honors)))


def render_sql(conn, plan: Plan) -> str:
    """The plan as one transaction of plain SQL, which refuses to run where the database is not as the plan
    found it. The connection only says how to quote: nothing is executed."""
    import psycopg

    cursor = psycopg.ClientCursor(conn)
    statements = [cursor.mogrify(sql, params) for sql, params in [_guard(plan.found), *plan.statements]]
    head = ["BEGIN", "SET LOCAL client_encoding = 'UTF8'"]  # the file is UTF-8, whatever psql is set to
    return "\n".join(f"{statement};" for statement in [*head, *statements, "COMMIT"]) + "\n"


def _check_sql_path(path: pathlib.Path) -> None:
    """The file carries the texts, and this repository is public."""
    folder = path.resolve().parent
    if any((parent / "backend" / "migrations" / "012_programs.sql").exists() for parent in (folder, *folder.parents)):
        raise ImportError_(f"{path} está dentro de una copia de este repositorio, que es público: elige otra carpeta")
    if not folder.is_dir():
        raise ImportError_(f"no existe la carpeta {folder}")


def write_sql(path: pathlib.Path, sql: str) -> None:
    _check_sql_path(path)
    try:
        path.write_text(sql, encoding="utf-8", newline="\n")
    except OSError as exc:
        raise ImportError_(f"no se pudo escribir {path}: {exc.strerror}") from None


# ----------------------------------------------------------------------------
# What is stored, against the source: check() only reads
# ----------------------------------------------------------------------------
class _StoredRequirement(NamedTuple):
    position: int
    label: str
    section: str  # slug
    kind: str
    evidence_required: bool
    target_program_id: uuid.UUID | None
    text: str | None  # in `es`, as the rest; None only when that row is missing
    instructions: str | None
    source: str | None
    source_url: str | None
    license: str | None


def check(conn, programs: list[Program], *, prefix: str = "") -> list[str]:
    """How the database differs from these programs, one line per difference; empty when it does not.
    Of each program, the highest version, whatever its status: see compared(). No line carries a text.
    Compared: the fixed fields of the program and of its `es` translation, names and descriptions; the
    sections; and of each requirement its place, its `es` text with source, link and license, the evidence
    its stored kind asks for, the program it asks for (any version of it), and that its kind is one of KINDS.
    Not compared, because they depend on the honor catalogue: whether a requirement is HONOR or FREE, and
    its target honor. Nor are the code and the image, which a program that already existed keeps."""
    differences = []
    with conn.cursor() as cur:
        ministries = _ministries(cur, {p.spec.ministry for p in programs})
        for program in programs:
            slug, ministry_id = _tag(prefix, program.spec.slug), ministries[program.spec.ministry]
            program_id = _stored(cur, ministry_id, slug)[0]
            if program_id is None:
                differences.append(f"{slug}: no está en la base")
                continue
            # by slug of the table; any version: a published program keeps pointing at the one it was loaded with
            targets = {target: {row[0] for row in _family(cur, ministry_id, _tag(prefix, target))}
                       for target in {r.program_slug for r in program.requirements if r.program_slug}}
            cur.execute("SELECT slug FROM programs WHERE id = %s", (program_id,))
            slug = cur.fetchone()[0]  # the one of the version that is looked at
            differences += _program_differences(cur, program, program_id, slug, _tag(prefix, program.spec.name, " "))
            differences += _section_differences(cur, program, program_id, slug)
            differences += _requirement_differences(cur, program, program_id, slug, targets)
    return differences


def compared(conn, programs: list[Program], *, prefix: str = "") -> list[tuple[str, int, str, int]]:
    """What check() looks at of each program that is stored: (slug, version, status, how many versions it has)."""
    with conn.cursor() as cur:
        ministries = _ministries(cur, {p.spec.ministry for p in programs})
        families = [_family(cur, ministries[p.spec.ministry], _tag(prefix, p.spec.slug)) for p in programs]
    return [(*family[0][1:], len(family)) for family in families if family]


def _family(cur, ministry_id, slug: str) -> list[tuple]:
    """(id, slug, version, status) of every version of a program, the highest first."""
    cur.execute("SELECT id, slug, version, status FROM programs WHERE ministry_id = %s AND (slug = %s OR slug ~ %s)"
                " ORDER BY version DESC", (ministry_id, slug, _versions(slug)))
    return cur.fetchall()


def _digest(text: str | None) -> str:
    return "nada" if text is None else hashlib.sha256(text.encode()).hexdigest()[:12]


def _compare(what: str, stored: str | None, expected: str | None) -> list[str]:
    if stored == expected:
        return []
    return [f"{what} no coincide (guardado {_digest(stored)}, fuente {_digest(expected)})"]


def _fixed(what: str, stored, expected) -> list[str]:
    """For what is not a text: it says what it should be, and never what is stored."""
    if stored == expected:
        return []
    return [f"{what} debía quedar sin valor" if expected is None else f"{what} no es {expected}"]


def _program_differences(cur, program: Program, program_id, slug: str, name: str) -> list[str]:
    spec = program.spec
    cur.execute("SELECT kind, issuer_level, sort_order, authority, source, source_url, license, name, description"
                " FROM programs WHERE id = %s", (program_id,))
    *fixed, stored_name, description = cur.fetchone()
    differences = []
    for what, stored, expected in zip(
            ("el tipo", "el nivel que inviste", "el orden", "la autoridad", "la fuente", "el enlace de la fuente",
             "la licencia"),
            fixed,
            (spec.kind, spec.issuer_level, spec.sort_order, AUTHORITY, SOURCE, program.source_url, LICENSE)):
        differences += _fixed(f"{slug}: {what}", stored, expected)
    differences += _compare(f"{slug}: el nombre", stored_name, name)
    differences += _compare(f"{slug}: la descripción", description, program.description)
    cur.execute("SELECT name, description, source, source_url, license FROM program_translations"
                " WHERE program_id = %s AND locale = %s", (program_id, LOCALE))
    if translation := cur.fetchone():
        translated_name, translated, source, source_url, license_ = translation
        differences += _compare(f"{slug}: el nombre en {LOCALE}", translated_name, name)
        differences += _compare(f"{slug}: la descripción en {LOCALE}", translated, program.description)
        differences += _fixed(f"{slug}: la fuente en {LOCALE}", source, SOURCE)
        differences += _fixed(f"{slug}: el enlace de la fuente en {LOCALE}", source_url, program.source_url)
        differences += _fixed(f"{slug}: la licencia en {LOCALE}", license_, LICENSE)
    else:
        differences.append(f"{slug}: falta la traducción en {LOCALE}")
    cur.execute("SELECT locale FROM program_translations WHERE program_id = %s AND locale <> %s ORDER BY locale",
                (program_id, LOCALE))
    return differences + [f"{slug}: hay un texto en «{locale}»" for locale, in cur.fetchall()]


def _section_differences(cur, program: Program, program_id, slug: str) -> list[str]:
    cur.execute("SELECT s.slug, s.position, s.name, t.name FROM program_sections s"
                " LEFT JOIN program_section_translations t ON t.section_id = s.id AND t.locale = %s"
                " WHERE s.program_id = %s ORDER BY s.position", (LOCALE, program_id))
    stored = {row[0]: row[1:] for row in cur.fetchall()}
    differences = []
    for position, section in enumerate(program.sections, start=1):
        where = f"{slug}, sección {section.slug}"
        if section.slug not in stored:
            differences.append(f"{where}: falta")
            continue
        stored_position, name, translated = stored.pop(section.slug)
        if stored_position != position:
            differences.append(f"{where}: está en la posición {stored_position} y en la fuente en la {position}")
        differences += _compare(f"{where}: el nombre", name, section.name)
        differences += _compare(f"{where}: el nombre en {LOCALE}", translated, section.name)
    differences += [f"{slug}, sección {extra}: no está en la fuente" for extra in stored]
    cur.execute("SELECT s.slug, t.locale FROM program_sections s JOIN program_section_translations t"
                " ON t.section_id = s.id WHERE s.program_id = %s AND t.locale <> %s ORDER BY s.position, t.locale",
                (program_id, LOCALE))
    return differences + [f"{slug}, sección {section}: hay un texto en «{locale}»"
                          for section, locale in cur.fetchall()]


def _requirement_differences(cur, program: Program, program_id, slug: str,
                             targets: dict[str, set]) -> list[str]:
    cur.execute("SELECT r.position, r.label, s.slug, r.kind, r.evidence_required, r.target_program_id, t.description,"
                " t.instructions, t.source, t.source_url, t.license"
                " FROM program_requirements r JOIN program_sections s ON s.id = r.section_id"
                " LEFT JOIN program_requirement_texts t ON t.requirement_id = r.id AND t.locale = %s"
                " WHERE r.program_id = %s ORDER BY r.position", (LOCALE, program_id))
    pending = [_StoredRequirement(*row) for row in cur.fetchall()]
    differences = []
    for section in program.sections:
        for requirement in section.requirements:
            where = f"{slug} {requirement.label}"
            same_label = [row for row in pending if row.label == requirement.label]
            if not same_label:
                differences.append(f"{where}: falta")
                continue
            row = next((r for r in same_label if r.position == requirement.position), same_label[0])
            pending.remove(row)
            found = []
            if row.position != requirement.position:
                found.append(f"está en la posición {row.position} y en la fuente en la {requirement.position}")
            if row.section != section.slug:
                found.append("está en otra sección")
            if row.kind not in KINDS:
                found.append(f"es de tipo {row.kind}, que este importador no escribe")
            if target := requirement.program_slug:
                if row.kind != "PROGRAM" or row.target_program_id not in targets[target]:
                    found.append("no pide la clase básica" if requirement.source == BASE_SOURCE
                                 else f"no pide el programa {target}")
            elif row.kind == "PROGRAM":
                found.append("pide un programa, y en la fuente no")
            if row.kind in KINDS and row.evidence_required != (row.kind != "FREE"):
                found.append(f"pide evidencia, y un requisito {row.kind} no la pide" if row.evidence_required
                             else f"no pide evidencia, y un requisito {row.kind} la pide")
            found += _compare("el texto", row.text, requirement.text)
            if row.text is not None:
                found += _fixed("la fuente del texto", row.source, requirement.source)
                found += _fixed("el enlace de la fuente del texto", row.source_url, requirement.source_url)
                found += _fixed("la licencia del texto", row.license, requirement.license)
            if row.instructions is not None:
                found.append("tiene instrucciones, y la fuente no trae")
            if found:
                differences.append(f"{where}: {'; '.join(found)}")
    differences += [f"{slug} {row.label}: no está en la fuente (posición {row.position})" for row in pending]
    cur.execute("SELECT r.label, t.locale FROM program_requirements r JOIN program_requirement_texts t"
                " ON t.requirement_id = r.id WHERE r.program_id = %s AND t.locale <> %s ORDER BY r.position, t.locale",
                (program_id, LOCALE))
    return differences + [f"{slug} {label}: hay un texto en «{locale}»" for label, locale in cur.fetchall()]


# ----------------------------------------------------------------------------
# Command line
# ----------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-dir", required=True, type=pathlib.Path,
                        help="carpeta con los JSON de la fuente (no están en este repositorio)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="por defecto: todo en una transacción y ROLLBACK")
    mode.add_argument("--commit", action="store_true", help="escribe en DATABASE_URL")
    mode.add_argument("--sql-out", type=pathlib.Path, metavar="ARCHIVO",
                      help="no escribe en DATABASE_URL: deja el mismo cambio en un archivo SQL")
    mode.add_argument("--check", action="store_true",
                      help="solo lee: compara lo guardado en DATABASE_URL con la fuente")
    parser.add_argument("--publish", action="store_true",
                        help="publica los borradores de la tabla, con las comprobaciones de la ruta")
    parser.add_argument("--operator", default=os.environ.get("USER"), help="quién importa (audit_log)")
    args = parser.parse_args(argv)
    if args.check and args.publish:
        parser.error("--check solo lee: no se combina con --publish")
    url = os.environ.get("DATABASE_URL")
    if (args.commit or args.sql_out or args.check) and not url:
        sys.exit("Set DATABASE_URL")
    try:
        if args.sql_out:
            args.sql_out = args.sql_out.expanduser()
            _check_sql_path(args.sql_out)
        programs = build(load(args.data_dir.expanduser()))
    except ImportError_ as exc:
        sys.exit(f"ERROR: {exc}")
    if args.sql_out:
        _main_sql_out(url, programs, args)
        return
    if args.check:
        _main_check(url, programs)
        return
    if url:
        with connect(url) as conn:
            try:
                report = run(conn, programs, operator=args.operator, publish=args.publish)
            except ImportError_ as exc:
                conn.rollback()
                sys.exit(f"ERROR: {exc}")
            if args.commit:
                conn.commit()
            else:
                conn.rollback()
        _print_report(report)
    else:
        for program in programs:
            print(f"{program.spec.ministry}/{program.spec.slug}: {len(program.sections)} secciones,"
                  f" {len(program.requirements)} requisitos")
    for stem, reason in SKIPPED.items():
        print(f"{stem}: no se carga ({reason})")
    print(f"Total: {len(programs)} programas, {sum(len(p.sections) for p in programs)} secciones,"
          f" {sum(len(p.requirements) for p in programs)} requisitos")
    if not url:
        print("Sin DATABASE_URL: solo se validaron los datos.")
    elif not args.commit:
        print("SIMULACRO: nada se ha escrito (ROLLBACK). Repite con --commit.")
    elif not args.publish:
        print("Entran como BORRADOR: publicarlas lo decide el propietario.")


def _main_sql_out(url: str, programs: list[Program], args: argparse.Namespace) -> None:
    try:
        with connect(url) as conn:
            planned = plan(conn, programs, operator=args.operator, publish=args.publish)
            sql = render_sql(conn, planned) if planned.statements else None
            conn.rollback()
        if sql:
            write_sql(args.sql_out, sql)
    except ImportError_ as exc:
        sys.exit(f"ERROR: {exc}")
    _print_report(planned.report)
    if not sql:
        print("No hay nada que cambiar: no se ha escrito ningún archivo.")
        if args.sql_out.exists():
            print(f"El archivo que ya había en {args.sql_out} se ha dejado como estaba: NO es el plan actual.")
        return
    print(f"{args.sql_out}: {len(planned.statements)} sentencias. En la base conectada no se ha escrito nada.")
    print(APPLY_ONCE)
    print("Lleva los textos del currículo: no lo guardes en un repositorio público.")


def _main_check(url: str, programs: list[Program]) -> None:
    import psycopg

    try:
        with connect(url) as conn:
            conn.read_only = True
            conn.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ  # all the queries see the same moment
            differences = check(conn, programs)
            looked_at = compared(conn, programs)
            conn.rollback()
    except ImportError_ as exc:
        sys.exit(f"ERROR: {exc}")
    if differences:
        print("\n".join(differences))
        sys.exit(1)
    requirements = [r for p in programs for r in p.requirements]
    base = sum(r.source == BASE_SOURCE for r in requirements)
    statuses = [status for _, _, status, _ in looked_at]
    counts = ", ".join(f"{statuses.count(s)} {s}" for s in ("DRAFT", "PUBLISHED", "ARCHIVED") if s in statuses)
    print(f"Sin diferencias: {len(programs)} programas ({counts}), {len(requirements) - base} requisitos de la fuente"
          f" y {base} «{BASE_LABEL}».")
    for slug, version, status, versions in looked_at:
        if versions > 1:
            print(f"{slug}: hay {versions} versiones de este programa; se comparó la {version}, que está en {status}.")


def _print_report(report: dict) -> None:
    for program in report["programs"]:
        kinds = ", ".join(f"{kind} {count}" for kind, count in program["kinds"].items())
        print(f"{program['ministry']}/{program['slug']}: {program['action']}, {program['sections']} secciones,"
              f" {program['requirements']} requisitos, {kinds}")
        for item in program["honors_not_linked"]:
            print(f"    sin enlazar {item['label']}: {', '.join(item['honors'])} ({item['reason']})")
    print(f"created {report['created']}, updated {report['updated']}, unchanged {report['unchanged']},"
          f" skipped {len(report['skipped_not_draft'])}, published {report['published']}")
    if report["skipped_not_draft"]:
        print("No se tocan, porque no son borradores: " + ", ".join(report["skipped_not_draft"]))


if __name__ == "__main__":
    main()
