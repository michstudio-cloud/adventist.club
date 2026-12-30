"""Compose the classes of the Inter-American Division (Amigo … Guía with their advanced classes, Guía
Mayor, its two follow-ups and Líder Juvenil) as programs of the catalogue (012_programs.sql), in Spanish.

    python import_iad_curriculum.py --data-dir CARPETA      # valida y dice qué escribiría

The texts are NOT in this repository, which is public: the folder with the JSON files is always given
by hand and has no default. Nothing is downloaded here. For now this script only validates the source
and prints what it would write: it does not open a database.

Rules:
  * the folder must be exactly the one the table PROGRAMS was written for: a missing file, a new one or
    a level nobody mapped stops the run. The files of SKIPPED are known and not loaded;
  * errors name file, level and position, never the text of a requirement;
  * one requirement of the source is one requirement here; its options go below its text, one per line:
    «a. …» for the first level, 4 spaces for the second and 6 for the third, without letters. No word of
    the source is changed;
  * label: the numeral of the section and the number of the requirement in it («II.3»); without a numeral,
    the position of the section in the source («3.2»); in the seminars, always «S» and that position («S2.1»);
  * a section without requirements is not written; the labels of the others do not move;
  * an advanced class begins with a requirement of our own, «Base», that asks for its basic class;
  * a PROGRAM requirement of the source points at a program only when PROGRAM_LINKS says so;
  * an honor may be linked only when the source asks for it as an honor, names a single one and wants one.
"""
# No `from __future__ import annotations` here: with it, @dataclass needs the module in sys.modules, and
# the tests load this script by path.
import argparse
import json
import os
import pathlib
import re
import sys
import unicodedata
from dataclasses import dataclass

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
# Command line
# ----------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-dir", required=True, type=pathlib.Path,
                        help="carpeta con los JSON de la fuente (no están en este repositorio)")
    args = parser.parse_args(argv)
    try:
        programs = build(load(args.data_dir.expanduser()))
    except ImportError_ as exc:
        sys.exit(f"ERROR: {exc}")
    for program in programs:
        print(f"{program.spec.ministry}/{program.spec.slug}: {len(program.sections)} secciones,"
              f" {len(program.requirements)} requisitos")
    for stem, reason in SKIPPED.items():
        print(f"{stem}: no se carga ({reason})")
    print(f"Total: {len(programs)} programas, {sum(len(p.sections) for p in programs)} secciones,"
          f" {sum(len(p.requirements) for p in programs)} requisitos")
    if not os.environ.get("DATABASE_URL"):
        print("Sin DATABASE_URL: solo se validaron los datos.")


if __name__ == "__main__":
    main()
