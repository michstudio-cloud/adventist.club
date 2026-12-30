"""Clases de la Interamericana · la fuente: la tabla de programas, la validación y cómo se compone
cada requisito, sin base de datos (migrations/import_iad_curriculum.py).

The source here is invented (tests/data/iad_curriculum): the real texts are not in this repository.
"""

import hashlib
import json
import re
import shutil

import pytest

from tests.iad_helpers import BACKEND_DIR, FIXTURES, built, importer, program

EXPECTED = [
    ("pathfinders", "amigo", "CLASS", "CLUB", 1, "AMIGO"),
    ("pathfinders", "companero", "CLASS", "CLUB", 2, "COMPANERO"),
    ("pathfinders", "explorador", "CLASS", "CLUB", 3, "EXPLORADOR"),
    ("pathfinders", "orientador", "CLASS", "CLUB", 4, "ORIENTADOR"),
    ("pathfinders", "viajero", "CLASS", "CLUB", 5, "VIAJERO"),
    ("pathfinders", "guia", "CLASS", "CLUB", 6, "GUIA"),
    ("pathfinders", "amigo-de-la-naturaleza", "CLASS", "CLUB", 11, "AMIGO-AV"),
    ("pathfinders", "companero-de-excursionismo", "CLASS", "CLUB", 12, "COMPANERO-AV"),
    ("pathfinders", "explorador-de-campo-y-bosque", "CLASS", "CLUB", 13, "EXPLORADOR-AV"),
    ("pathfinders", "orientador-de-nuevas-fronteras", "CLASS", "CLUB", 14, "ORIENTADOR-AV"),
    ("pathfinders", "viajero-al-aire-libre", "CLASS", "CLUB", 15, "VIAJERO-AV"),
    ("pathfinders", "guia-de-vida-primitiva", "CLASS", "CLUB", 16, "GUIA-AV"),
    ("master-guides", "guia-mayor", "CURRICULUM", "ASSOCIATION", 1, "GUIA-MAYOR"),
    ("master-guides", "guia-mayor-avanzado", "CURRICULUM", "ASSOCIATION", 2, "GUIA-MAYOR-AV"),
    ("master-guides", "guia-mayor-instructor", "CURRICULUM", "ASSOCIATION", 3, "GUIA-MAYOR-IN"),
    ("youth", "lider-juvenil", "CURRICULUM", "ASSOCIATION", 1, "LIDER-JUVENIL"),
]
NAMES = ["Amigo", "Compañero", "Explorador", "Orientador", "Viajero", "Guía", "Amigo de la Naturaleza",
         "Compañero de Excursionismo", "Explorador de Campo y Bosque", "Orientador de Nuevas Fronteras",
         "Viajero al Aire Libre", "Guía de Vida Primitiva", "Guía Mayor", "Guía Mayor Avanzado",
         "Guía Mayor Instructor", "Líder Juvenil"]

# Every folder under data/ and migrations/data/: how many files and a hash of their names. The curriculum
# texts must never land there (this repository is public). A later sprint that adds a file on purpose
# updates the line of its folder.
DATA_TREE = {
    "data": (13, "5f18dabd3e0d2849"),
    "data/adventurer_awards/svg": (162, "80c8e3957ca2dfc5"),
    "data/adventurer_awards/webp": (164, "7793e183195fec80"),
    "data/adventurer_classes": (6, "d005f68baa6981ce"),
    "data/official_requirements/en": (3, "a6f3ad1e0e587a04"),
    "data/official_requirements/es": (4, "fad4dbcc87825c59"),
    "data/official_requirements/pt-BR": (1, "db60707c73d57ed3"),
    "data/requirement_translations": (1, "a6a09e4b892eb875"),
    "data/requirement_translations/en": (301, "9baa18cb5a7402a7"),
    "data/requirement_translations/es": (61, "208e45cfa7bd8ef1"),
    "data/requirement_translations/pt-BR": (970, "885e0389cdac9ced"),
    "migrations/data": (5, "b50d0eac1a8ee539"),
}


def labels(slug: str) -> list[str]:
    return [r.label for r in program(built(), slug).requirements]


def source(stem: str) -> dict:
    return json.loads((FIXTURES / f"{stem}.json").read_text(encoding="utf-8"))


def _tree() -> dict[str, tuple[int, str]]:
    tree = {}
    for root in ("data", "migrations/data"):
        base = BACKEND_DIR / root
        for folder in (base, *(p for p in base.rglob("*") if p.is_dir())):
            names = sorted(p.name for p in folder.iterdir() if p.is_file() and not p.name.startswith("."))
            if names:
                digest = hashlib.sha256("\n".join(names).encode()).hexdigest()[:16]
                tree[folder.relative_to(BACKEND_DIR).as_posix()] = (len(names), digest)
    return tree


# ----------------------------------------------------------------------------
# The table
# ----------------------------------------------------------------------------
def test_the_table_is_the_one_of_the_design():
    assert [(s.ministry, s.slug, s.kind, s.issuer_level, s.sort_order, s.code) for s in importer.PROGRAMS] == EXPECTED
    assert [s.name for s in importer.PROGRAMS] == NAMES
    assert len({s.file for s in importer.PROGRAMS}) == 10 and len(importer.SKIPPED) == 8
    # each advanced class is the ADVANCED level of the file of its basic
    basics = {s.slug: s for s in importer.PROGRAMS}
    advanced = [s for s in importer.PROGRAMS if s.base]
    assert [s.base for s in advanced] == ["amigo", "companero", "explorador", "orientador", "viajero", "guia"]
    assert all(s.levels == ("ADVANCED",) and s.file == basics[s.base].file for s in advanced)
    assert basics["lider-juvenil"].levels == ("BASIC", "SEMINARS")
    assert len(importer.LICENSE) == 40


# ----------------------------------------------------------------------------
# How a requirement is composed
# ----------------------------------------------------------------------------
def test_labels_with_and_without_numeral_and_seminars():
    assert labels("amigo") == ["I.1", "I.2", "II.1", "II.2", "II.3", "III.1"]
    assert labels("amigo-de-la-naturaleza") == ["Base", "I.1", "III.1"]  # II is empty: skipped, III keeps its numeral
    assert labels("viajero-al-aire-libre") == ["Base", "1.1"]
    assert labels("guia-mayor-avanzado") == ["1.1", "1.2", "I.1"]
    assert labels("lider-juvenil") == ["1.1", "2.1", "2.2", "S1.1", "S1.2", "S3.1"]


def test_positions_run_across_the_program_and_empty_sections_are_not_written():
    for p in built():
        assert [r.position for r in p.requirements] == list(range(1, len(p.requirements) + 1))
        assert all(s.requirements for s in p.sections)
    assert [s.name for s in program(built(), "amigo-de-la-naturaleza").sections] == [
        "Más asuntos del farol", "Regreso de la tortuga"]


def test_section_slugs_have_no_accents_fit_in_80_and_do_not_repeat(tmp_path):
    def rename(data):
        sections = data["levels"][0]["sections"]
        sections[0]["name"] = "¡Ñandú & Cigüeña!  (Uno)"
        sections[1]["name"] = sections[2]["name"] = "a" * 90

    data = importer.load(_copy(tmp_path, "pathfinders--amigo", rename))
    slugs = [s.slug for s in program(importer.build(data), "amigo").sections]
    assert slugs == ["nandu-ciguena-uno", "a" * 80, "a" * 78 + "-2"]


def test_nested_options_become_lettered_and_indented_lines():
    assert importer.describe({"text": "T", "options": [
        {"position": 1, "text": "o1", "options": [
            {"position": 1, "text": "n1", "options": [{"position": 1, "text": "m1"}, {"position": 2, "text": "m2"}]},
            {"position": 2, "text": "n2"}]},
        {"position": 2, "text": "o2"}]}) == "T\na. o1\n    n1\n      m1\n      m2\n    n2\nb. o2"
    assert importer.describe({"text": "T", "options": None}) == "T"


def _source_lines(item: dict) -> list[str]:
    """The text and then its options, depth first: read here from the source, not with the importer."""
    return [item["text"], *(line for option in item.get("options") or [] for line in _source_lines(option))]


def _stripped(text: str) -> list[str]:
    first, *rest = text.split("\n")
    return [first, *(line.lstrip(" ") if line.startswith(" ") else re.sub(r"^[a-z]\. ", "", line) for line in rest)]


def test_every_stored_text_is_the_source_word_for_word():
    compared = 0
    for p in built():
        levels = {level["level"]: level for level in source(p.spec.file)["levels"]}
        source_texts = [_source_lines(r) for name in p.spec.levels for s in levels[name]["sections"]
                        for r in s["requirements"]]
        stripped_lines = [_stripped(r.text) for r in p.requirements if r.source != importer.BASE_SOURCE]
        assert stripped_lines == source_texts, p.spec.slug
        compared += len(source_texts)
    assert compared == 32


def test_the_requirements_of_the_source_say_where_they_come_from():
    for p in built():
        url = source(p.spec.file)["source_url"]
        assert p.source_url == url
        assert {(r.source, r.source_url, r.license) for r in p.requirements if r.label != "Base"} == {
            ("mundoja.org", url, "© GC Youth Ministries, permiso pendiente")}


def test_the_advanced_class_asks_for_its_basic_first():
    first = program(built(), "amigo-de-la-naturaleza").requirements[0]
    assert (first.position, first.label, first.text) == (1, "Base", "Haber completado la clase de Amigo.")
    assert (first.program_slug, first.source, first.source_url, first.license) == ("amigo", "adventist.club", None, None)
    assert first.app_kind == "PROGRAM"
    assert sum(r.label == "Base" for p in built() for r in p.requirements) == 6


def test_the_only_program_link_of_the_source_is_guia_mayor():
    linked = {(p.spec.slug, r.label): r.program_slug for p in built() for r in p.requirements
              if r.program_slug and r.label != "Base"}
    assert linked == {("guia-mayor-avanzado", "1.2"): "guia-mayor"}


def test_the_intro_is_the_description_and_absent_means_none():
    programs = built()
    for slug, stem, level in (("viajero-al-aire-libre", "pathfinders--viajero", 1),
                              ("guia-de-vida-primitiva", "pathfinders--guia", 1),
                              ("guia-mayor-instructor", "master-guides--guia-mayor-instructor", 0)):
        intro = source(stem)["levels"][level]["intro"]
        assert intro and program(programs, slug).description == intro
    assert program(programs, "amigo").description is None


def test_the_intros_of_two_levels_are_joined_with_a_blank_line(tmp_path):
    def add_intros(data):
        data["levels"][0]["intro"], data["levels"][1]["intro"] = "Uno.", "Dos."

    data = importer.load(_copy(tmp_path, "youth-leader--lider-juvenil", add_intros))
    assert program(importer.build(data), "lider-juvenil").description == "Uno.\n\nDos."


# ----------------------------------------------------------------------------
# Honors
# ----------------------------------------------------------------------------
def _requirement(app_kind: str = "HONOR", honors: tuple = ("Nudos de fantasía",), single: bool = True):
    return importer.Requirement(position=1, label="I.1", text="T", app_kind=app_kind, honors=honors, single=single,
                                program_slug=None, source="mundoja.org", source_url=None, license=None)


def test_which_honors_may_be_linked():
    candidate = importer.honor_candidate
    two = ("Nudos de fantasía", "Faros antiguos")
    assert candidate(_requirement()) == ("Nudos de fantasía", None)
    assert candidate(_requirement(honors=())) == (None, None)
    assert candidate(_requirement(app_kind="FREE")) == (None, "la fuente no lo pide como especialidad")
    assert candidate(_requirement(honors=two)) == (None, "nombra varias especialidades")
    assert candidate(_requirement(single=False)) == (None, "pide más de una, o una a elegir")
    # the order of the reasons
    assert candidate(_requirement("FREE", two, False)) == (None, "la fuente no lo pide como especialidad")
    assert candidate(_requirement("HONOR", two, False)) == (None, "nombra varias especialidades")


@pytest.mark.parametrize("quantity, choose, single", [
    (None, None, True),
    ({"amount": 1, "unit": "especialidad"}, None, True),
    ({"amount": 2, "unit": "especialidades"}, None, False),
    (None, {"count": 1, "of": 3}, False),
])
def test_single_comes_from_quantity_and_choose(quantity, choose, single, tmp_path):
    def change(data):
        data["levels"][0]["sections"][1]["requirements"][0].update(quantity=quantity, choose=choose)

    data = importer.load(_copy(tmp_path, "pathfinders--amigo", change))
    assert program(importer.build(data), "amigo").requirements[2].single is single


# ----------------------------------------------------------------------------
# Validation
# ----------------------------------------------------------------------------
def _copy(tmp_path, stem: str, change):
    """A copy of the invented source with one change in one file."""
    folder = shutil.copytree(FIXTURES, tmp_path / "source")
    path = folder / f"{stem}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return folder


def _amigo(section: int = 0, requirement: int = 0):
    return lambda data: data["levels"][0]["sections"][section]["requirements"][requirement]


def _set(pick, **values):
    return lambda data: pick(data).update(values)


def _option(text: str):
    return lambda data: _amigo()(data)["options"][1].update(text=text)


def _fourth_level(data):
    _amigo()(data)["options"] = [{"position": 1, "text": "SECRETO", "options": [
        {"position": 1, "text": "SECRETO", "options": [
            {"position": 1, "text": "SECRETO", "options": [{"position": 1, "text": "SECRETO"}]}]}]}]


def _section(section: int = 0):
    return lambda data: data["levels"][0]["sections"][section]


AMIGO, ADVANCED_GM = "pathfinders--amigo", "master-guides--guia-mayor-avanzado"
IN_I1 = "BASIC, sección 1, requisito 1"


@pytest.mark.parametrize("stem, change, where, reason", [
    pytest.param(AMIGO, _set(_amigo(), text=""), IN_I1, "el texto está vacío", id="empty text"),
    pytest.param(AMIGO, _option("SECRETO\nroto"), IN_I1, "un inciso tiene un salto de línea",
                 id="line break in an option"),
    pytest.param(AMIGO, _set(_amigo(), text="SECRETO "), IN_I1, "empieza o termina con espacios", id="trailing space"),
    pytest.param(AMIGO, _fourth_level, IN_I1, "incisos de más de 3 niveles", id="fourth level of options"),
    pytest.param(AMIGO, _set(_amigo(), options=[{"position": i, "text": "SECRETO"} for i in range(1, 28)]), IN_I1,
                 "más de 26 incisos", id="27 options"),
    pytest.param(AMIGO, _set(_amigo(), options="SECRETO"), IN_I1, "los incisos deben ser una lista de objetos",
                 id="options is a string"),
    pytest.param(AMIGO, _set(_amigo(), options=["SECRETO"]), IN_I1, "los incisos deben ser una lista de objetos",
                 id="an option is a string"),
    pytest.param(AMIGO, _set(_amigo(), options=[{"position": 1, "text": "SECRETO", "options": {"text": "SECRETO"}}]),
                 IN_I1, "los incisos deben ser una lista de objetos", id="nested options are an object"),
    pytest.param(AMIGO, _set(_amigo(), honors="SECRETO"), IN_I1, "'honors' debe ser una lista", id="honors is a string"),
    pytest.param(AMIGO, _set(_amigo(), honors=[{"name": "SECRETO"}]), IN_I1, "el nombre de una especialidad",
                 id="an honor is an object"),
    pytest.param(AMIGO, _set(_amigo(), quantity="SECRETO"), IN_I1, "'quantity' debe ser un objeto",
                 id="quantity is a string"),
    pytest.param(AMIGO, _set(_amigo(), quantity=[2]), IN_I1, "'quantity' debe ser un objeto", id="quantity is a list"),
    pytest.param(AMIGO, _set(_amigo(), app_kind=None), IN_I1, "falta 'app_kind'", id="no app_kind"),
    pytest.param(AMIGO, _set(_amigo(0, 1), position=3), "BASIC, sección 1", "los requisitos deben ir de 1 a N",
                 id="gap in the requirements"),
    pytest.param(AMIGO, _set(_section(1), position=4), "BASIC", "las secciones deben ir de 1 a N",
                 id="gap in the sections"),
    pytest.param(AMIGO, _set(_section(), name="S" * 181), "BASIC, sección 1", "pasa de 180 caracteres",
                 id="long section name"),
    pytest.param(AMIGO, _set(_section(), name=" SECRETO"), "BASIC, sección 1",
                 "el nombre empieza o termina con espacios", id="section name with a space"),
    pytest.param(AMIGO, _set(_section(), numeral=""), "BASIC, sección 1", "'numeral' debe ser", id="empty numeral"),
    pytest.param(AMIGO, _set(_section(), numeral="I "), "BASIC, sección 1", "'numeral' debe ser",
                 id="numeral with a space"),
    pytest.param(AMIGO, _set(_section(), numeral=1), "BASIC, sección 1", "'numeral' debe ser",
                 id="numeral is a number"),
    pytest.param(AMIGO, _set(_section(), numeral="XXXVIIIXXXV"), IN_I1, "pasa de 12 caracteres", id="long label"),
    pytest.param(AMIGO, _set(_section(1), numeral="I"), "BASIC, sección 2, requisito 1", "se repite en el programa",
                 id="repeated label"),
    pytest.param(AMIGO, lambda data: data.update(source_url="http://example.org/clases/amigo"), "source_url",
                 "debe empezar por https://", id="not https"),
    pytest.param("master-guides--emc", lambda data: data.update(source_url=None), "source_url",
                 "debe empezar por https://", id="a skipped file without source_url"),
    pytest.param(AMIGO, lambda data: data.update(levels=None), "levels", "debe ser una lista",
                 id="levels is not a list"),
    pytest.param(AMIGO, lambda data: _section()(data).pop("requirements"), "BASIC, sección 1",
                 "los requisitos deben ser una lista", id="a section without its list"),
    pytest.param(ADVANCED_GM, _set(_amigo(0, 1), app_kind="FREE"), "BASIC, sección 1, requisito 2",
                 "debía ser PROGRAM", id="the linked 1.2 is not PROGRAM"),
    pytest.param(ADVANCED_GM, lambda data: _section()(data)["requirements"].pop(), "BASIC, sección 1, requisito 2",
                 "no existe, y debía apuntar a un programa", id="the linked 1.2 is gone"),
])
def test_validation_stops_on(stem, change, where, reason, tmp_path):
    folder = _copy(tmp_path, stem, change)
    with pytest.raises(importer.ImportError_) as error:
        importer.load(folder)
    message = str(error.value)
    assert stem in message and where in message and reason in message
    assert "SECRETO" not in message and "farol" not in message and "sombrero" not in message


def test_options_and_honors_may_be_null(tmp_path):
    data = importer.load(_copy(tmp_path, AMIGO, _set(_amigo(), options=None, honors=None)))
    first = program(importer.build(data), "amigo").requirements[0]
    assert first.honors == () and "\n" not in first.text


def test_a_file_that_is_not_json_stops_without_showing_it(tmp_path):
    folder = _copy(tmp_path, AMIGO, lambda data: None)
    (folder / f"{AMIGO}.json").write_text('{"text": "SECRETO', encoding="utf-8")
    with pytest.raises(importer.ImportError_, match=AMIGO) as error:
        importer.load(folder)
    assert "SECRETO" not in str(error.value)


def test_the_folder_must_be_exactly_the_known_files(tmp_path):
    folder = shutil.copytree(FIXTURES, tmp_path / "source")
    (folder / "pathfinders--nuevo.json").write_text("{}", encoding="utf-8")
    with pytest.raises(importer.ImportError_, match="pathfinders--nuevo"):
        importer.load(folder)
    (folder / "pathfinders--nuevo.json").unlink()
    (folder / "ambassadors--embajadores.json").unlink()
    with pytest.raises(importer.ImportError_, match="ambassadors--embajadores"):
        importer.load(folder)


def test_a_level_nobody_mapped_stops(tmp_path):
    def extra(data):
        data["levels"].append({"level": "EXTRA", "title": "Extra", "intro": None, "sections": []})

    with pytest.raises(importer.ImportError_, match="pathfinders--guia.*EXTRA"):
        importer.load(_copy(tmp_path, "pathfinders--guia", extra))


def test_a_level_that_is_gone_stops(tmp_path):
    with pytest.raises(importer.ImportError_, match="pathfinders--guia.*ADVANCED"):
        importer.load(_copy(tmp_path, "pathfinders--guia", lambda data: data["levels"].pop()))


# ----------------------------------------------------------------------------
# The command line
# ----------------------------------------------------------------------------
def test_without_a_database_it_validates_and_says_what_it_would_write(monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    importer.main(["--data-dir", str(FIXTURES)])
    out = capsys.readouterr().out
    assert "16 programas, 23 secciones, 38 requisitos" in out
    assert "pathfinders/amigo: 3 secciones, 6 requisitos" in out
    assert all(stem in out and reason in out for stem, reason in importer.SKIPPED.items())
    assert "Sin DATABASE_URL" in out


def test_an_error_of_the_source_ends_the_run(monkeypatch, tmp_path):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    folder = _copy(tmp_path, AMIGO, _set(_amigo(), text=""))
    with pytest.raises(SystemExit, match=f"ERROR: {AMIGO}"):
        importer.main(["--data-dir", str(folder)])


def test_the_data_dir_is_mandatory():
    with pytest.raises(SystemExit):
        importer.main([])


def test_this_sprint_adds_no_file_to_the_public_data_folders():
    assert _tree() == DATA_TREE
