# Loaded classes (backend) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An importer that loads the 16 Inter-American programs (Pathfinder classes, Master Guide, Youth Leader) into the catalogue as drafts, word for word, from a private folder passed as an argument.

**Architecture:** One script in three layers. A pure layer reads and validates the source files and renders them into `Program` objects (no database). A planning layer reads the connected database and returns a `Plan`: the ordered list of SQL statements plus a report, writing nothing. Three thin consumers use that plan: execute it (`--commit`, or roll it back), render it as a SQL file (`--sql-out`), or, separately, compare a database with the source (`--check`).

**Tech Stack:** Python 3.12, psycopg 3 (sync), PostgreSQL, pytest + pytest-asyncio + httpx. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-29-clases-cargadas-design.md`, decisions D1–D8. D9 («La web») belongs to another plan: do not build it.

## Global Constraints

- The API repository is PUBLIC. No curriculum text, no personal data, no machine paths, no real e-mail addresses in any committed file or commit message. Fixtures are invented texts. The real data dir is only ever passed as an argument.
- No schema migration. No change to any API route's contract.
- Commits are local, on branch `feat/clases-cargadas`, in Spanish, conventional style like the existing log; never push, never open a PR, never touch production or any remote database.
- Never read or print `.env*` files. Tests run from `backend/` with: `TZ=UTC TEST_DATABASE_URL=postgresql://test@127.0.0.1:55432/pruebas .venv/bin/python -m pytest` (local Docker container `adventist-test-pg`; if it is stopped, `docker start adventist-test-pg`, and leave it running). Known unrelated failure: `tests/test_boot.py`.
- Destructive commands: never run `rm -r`, `rsync --delete`, `find -delete`, `git clean -x` or any bulk delete with a target built from a variable that might be empty; use a literal absolute path or `${VAR:?}` with a fixed prefix, never `"$VAR/"`. Copies made for a check go to a fixed path inside the scratchpad, never a computed one. Never chain a destructive command after `;` behind a step that may fail: use `&&` and `set -euo pipefail`. Before any recursive delete, print the resolved target and check it is inside the project or the scratchpad. Every brief written for a subagent repeats these rules. A PreToolUse hook enforces this; if it blocks a command, fix the path, never work around the hook.
- zsh does not word-split unquoted variables: write commands literally.

Also, for every task:

- Below, `PYTEST` stands for the full test command above; write it out in the shell. Tests marked `requires_db` are SKIPPED when the database is unreachable: a run that reports skips is not a pass.
- Errors that stop a run are `ImportError_` (the name the other importers use), with a message in Spanish; nothing is written.
- No message, report or exception prints a requirement's text. Labels, slugs, counts, hashes and names of honors may be printed.
- Never touched: a program that is PUBLISHED or ARCHIVED, the Adventurer classes, the five `emc-*` and the two `ejemplo-*` programs.
- Fixed values: `authority` `IAD`; `source` `mundoja.org`; `license` `© GC Youth Ministries, permiso pendiente` (exactly 40 characters, the width of the column); audit action `PROGRAM_IMPORT`; only locale `es`.
- Commit messages end with the attribution line your session gives you.

## Review Focus

1. **The source folder is not the one the table was written for** (a file missing, a new one, a level nobody mapped). It stops and names the file; it never loads the part it understands. → Task 1, `test_the_folder_must_be_exactly_the_known_files`.
2. **A later run finds the basic classes already published.** They are skipped and reported, and their advanced classes are still written, pointing at the published row. → Task 3, `test_a_published_basic_is_skipped_and_its_advanced_still_points_at_it`.
3. **The honor catalogue changes between two runs** (a second honor with the same name). The requirement stops being linked on the next run, and the report says why. → Task 2, `test_a_new_homonym_unlinks_on_the_next_run`.
4. **The SQL file is applied late**, when production is no longer the copy it was computed on. The whole file fails and nothing is written. → Task 4, `test_a_stale_sql_file_writes_nothing`.
5. **Texts with quotes, `%`, backslashes and accents.** They arrive unchanged through both write paths. → Task 4, `test_the_sql_file_leaves_what_commit_leaves` (the fixture has such a text).

## File Structure

| File | Responsibility |
| --- | --- |
| `backend/migrations/import_iad_curriculum.py` (new) | The importer: tables, reading, rendering, plan, execution, SQL file, check, command line |
| `backend/migrations/import_ay_classes.py` | The brake: a draft of authority `IAD` is not rewritten |
| `backend/tests/data/iad_curriculum/*.json` (new, 18) | Invented source, same file names and shape as the real one |
| `backend/tests/iad_helpers.py` (new) | Loads the importer by path; fixture folder; helpers shared by the test files |
| `backend/tests/test_iad_curriculum_source.py` (new) | No database: table, validation, rendering, frozen file list |
| `backend/tests/test_iad_curriculum_import.py` (new) | Database: plan, rewrite, report, publish, SQL file, check, API regressions |
| `backend/tests/test_ay_classes_import.py` | One test for the brake |
| `docs/ESTADO.md`, `backend/tests/data/README.md` | How it is run, what is not verified, what is the owner's |

---

### Task 1: The source: table, validation and rendering, without a database

**Files:**
- Create: `backend/migrations/import_iad_curriculum.py`
- Create: `backend/tests/data/iad_curriculum/` (18 JSON files), `backend/tests/iad_helpers.py`
- Modify: `backend/tests/data/README.md` (one paragraph: invented texts, never loaded into a real database)
- Test: `backend/tests/test_iad_curriculum_source.py`

**Interfaces:**
- Consumes: nothing.
- Produces, in the importer:

```python
IMPORTER = "import_iad_curriculum"; AUDIT_ACTION = "PROGRAM_IMPORT"
AUTHORITY = "IAD"; SOURCE = "mundoja.org"; LOCALE = "es"; HONOR_MINISTRY = "pathfinders"
LICENSE = "© GC Youth Ministries, permiso pendiente"
BASE_LABEL = "Base"; BASE_SOURCE = "adventist.club"
class ImportError_(Exception): ...

@dataclass(frozen=True)
class Spec:                # one row of the table below
    file: str; levels: tuple[str, ...]; ministry: str; slug: str; kind: str; issuer_level: str
    sort_order: int; name: str; code: str; base: str | None = None   # base: slug of the basic class

@dataclass(frozen=True)
class Requirement:
    position: int; label: str; text: str            # text: already rendered (D4)
    app_kind: str; honors: tuple[str, ...]; single: bool
    program_slug: str | None                        # target of a PROGRAM requirement
    source: str; source_url: str | None; license: str | None

@dataclass(frozen=True)
class Section:  slug: str; name: str; requirements: tuple[Requirement, ...]
@dataclass(frozen=True)
class Program:  spec: Spec; description: str | None; source_url: str; sections: tuple[Section, ...]
                # property `requirements`: all of them, in order

PROGRAMS: tuple[Spec, ...]                          # 16, in the order of the table
SKIPPED: dict[str, str]                             # 8 file stems -> reason
PROGRAM_LINKS: dict[tuple[str, str, int, int], str] # (slug, level, section position, requirement position) -> slug
def load(data_dir: pathlib.Path) -> dict[str, dict]     # file stem -> JSON; validated
def build(data: dict[str, dict]) -> list[Program]       # in the order of PROGRAMS
def describe(requirement: dict) -> str                  # source requirement -> stored text
def honor_candidate(requirement: Requirement) -> tuple[str | None, str | None]
def main(argv: list[str] | None = None) -> None
```

- Produces, in `tests/iad_helpers.py`: `importer` (the module, loaded by path as `tests/test_adventurer_classes_import.py::_load` does), `FIXTURES` (path of the invented folder), `built() -> list[Program]`, `program(programs, slug) -> Program`.

**The table** (`PROGRAMS`, D2; `code` is used only when the program does not exist yet):

| `file` | `levels` | ministry | `slug` | kind | issuer_level | order | name | code | base |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `pathfinders--amigo` | BASIC | `pathfinders` | `amigo` | CLASS | CLUB | 1 | Amigo | `AMIGO` | |
| `pathfinders--companero` | BASIC | `pathfinders` | `companero` | CLASS | CLUB | 2 | Compañero | `COMPANERO` | |
| `pathfinders--explorador` | BASIC | `pathfinders` | `explorador` | CLASS | CLUB | 3 | Explorador | `EXPLORADOR` | |
| `pathfinders--orientador` | BASIC | `pathfinders` | `orientador` | CLASS | CLUB | 4 | Orientador | `ORIENTADOR` | |
| `pathfinders--viajero` | BASIC | `pathfinders` | `viajero` | CLASS | CLUB | 5 | Viajero | `VIAJERO` | |
| `pathfinders--guia` | BASIC | `pathfinders` | `guia` | CLASS | CLUB | 6 | Guía | `GUIA` | |
| `pathfinders--amigo` | ADVANCED | `pathfinders` | `amigo-de-la-naturaleza` | CLASS | CLUB | 11 | Amigo de la Naturaleza | `AMIGO-AV` | `amigo` |
| `pathfinders--companero` | ADVANCED | `pathfinders` | `companero-de-excursionismo` | CLASS | CLUB | 12 | Compañero de Excursionismo | `COMPANERO-AV` | `companero` |
| `pathfinders--explorador` | ADVANCED | `pathfinders` | `explorador-de-campo-y-bosque` | CLASS | CLUB | 13 | Explorador de Campo y Bosque | `EXPLORADOR-AV` | `explorador` |
| `pathfinders--orientador` | ADVANCED | `pathfinders` | `orientador-de-nuevas-fronteras` | CLASS | CLUB | 14 | Orientador de Nuevas Fronteras | `ORIENTADOR-AV` | `orientador` |
| `pathfinders--viajero` | ADVANCED | `pathfinders` | `viajero-al-aire-libre` | CLASS | CLUB | 15 | Viajero al Aire Libre | `VIAJERO-AV` | `viajero` |
| `pathfinders--guia` | ADVANCED | `pathfinders` | `guia-de-vida-primitiva` | CLASS | CLUB | 16 | Guía de Vida Primitiva | `GUIA-AV` | `guia` |
| `master-guides--guia-mayor` | BASIC | `master-guides` | `guia-mayor` | CURRICULUM | ASSOCIATION | 1 | Guía Mayor | `GUIA-MAYOR` | |
| `master-guides--guia-mayor-avanzado` | BASIC | `master-guides` | `guia-mayor-avanzado` | CURRICULUM | ASSOCIATION | 2 | Guía Mayor Avanzado | `GUIA-MAYOR-AV` | |
| `master-guides--guia-mayor-instructor` | BASIC | `master-guides` | `guia-mayor-instructor` | CURRICULUM | ASSOCIATION | 3 | Guía Mayor Instructor | `GUIA-MAYOR-IN` | |
| `youth-leader--lider-juvenil` | BASIC, SEMINARS | `youth` | `lider-juvenil` | CURRICULUM | ASSOCIATION | 1 | Líder Juvenil | `LIDER-JUVENIL` | |

`SKIPPED`: the six `adventurers--*` (`abejas-industriosas`, `aves-madrugadoras`, `constructor`, `corderitos`, `manos-ayudadoras`, `rayos-de-sol`) → «ya publicadas, de la misma fuente»; `master-guides--emc` → «ya cargadas como certificaciones EMC, con más detalle»; `ambassadors--embajadores` → «la fuente no trae requisitos».

`PROGRAM_LINKS` has one entry: `("guia-mayor-avanzado", "BASIC", 1, 2): "guia-mayor"`. It is an error if that source requirement is not `app_kind` `PROGRAM`. Every other source `PROGRAM` requirement is FREE.

**Rendering rules (D4):**

- Label: `{numeral}.{n}`; without a numeral, `{section position in the source}.{n}`; in level `SEMINARS`, always `S{section position in the source}.{n}` whatever its numeral. `n` is the requirement's `position` in its section.
- Text: line 1 is `text`. First-level options: `a. …`, `b. …`, no indent, letter by order. Second level: 4 spaces and the text. Third level: 6 spaces and the text. **Nested lines carry no letter.** Each option is followed by its own children.
- A section with no requirements is not written. Stored section positions are 1..N over what is written; the label keeps the source position. `position` of requirements is 1..N across the program.
- Section slug: name without accents, lowercase, runs of anything else to `-`, at most 80 characters; a repeated one in the same program gets `-2`, `-3`….
- `description`: the `intro` of the program's levels that have one, joined with a blank line; `None` when none has.
- A spec with `base`: a first requirement in its first written section, label `Base`, text `Haber completado la clase de {name of the basic}.`, `app_kind` `PROGRAM`, `program_slug` the basic, `source` `adventist.club`, no `source_url`, no `license`. All others carry `SOURCE`, the file's `source_url` and `LICENSE`.
- `single`: `quantity` is null or its `amount` is 1, **and** `choose` is null.
- `honor_candidate` returns `(name, None)` when the requirement may be linked, `(None, None)` when it names no honor, and `(None, reason)` otherwise, checked in this order: `app_kind` is not HONOR → «la fuente no lo pide como especialidad»; more than one name → «nombra varias especialidades»; not `single` → «pide más de una, o una a elegir».

**Validation** (`load`, each failure an `ImportError_` naming file, level and position, never the text): the folder's `*.json` stems are exactly the 10 + 8 known ones; each file parses, has `levels` as a list, and an `https://` `source_url`; a loaded file has exactly the levels the table uses (all of them, no others); sections and requirements have positions 1..N; every `text` and `name` is non-empty, equal to its own `strip()` and has no line break; options are at most 3 deep and at most 26 in the first level; label ≤ 12 characters and unique in the program; section name ≤ 180. `options` and `honors` may be null.

**The invented source** (`tests/data/iad_curriculum/`, the 18 real file names, the real key names: top level `source_url, fetched_on, ministry, slug, name, page_title, authority, prerequisites, resources, site_notice, flags, levels`; level `level, title, intro, sections`; section `position, numeral, name, requirements`; requirement `position, text, nature, app_kind, choose, honors, quantity, options, notes`; option `position, text` and optionally `options`). `source_url` is `https://example.org/clases/<slug>`. All texts, section names and honor names are invented and mean nothing real:

| File | Content |
| --- | --- |
| `pathfinders--amigo` | BASIC: «I» two FREE (the first with 3 options; the second's text contains `'`, `%`, `\` and «ñ»); «II» three HONOR naming one honor each: `Nudos de fantasía`, `Cometas de papel`, `Faros antiguos`; «III» one HOURS (`quantity` 5 horas). ADVANCED: «I» one FREE, «II» empty, «III» one FREE |
| `pathfinders--companero`, `--explorador`, `--orientador` | BASIC and ADVANCED, each one section «I» with one FREE |
| `pathfinders--viajero`, `--guia` | BASIC as above; ADVANCED: an `intro`, one section with `numeral` null and one requirement of `app_kind` PROGRAM |
| `master-guides--guia-mayor` | «I»: one FREE with options nested to depth 3 (`o1` › `n1` › `m1, m2`; `o1` › `n2`; `o2`); one HONOR naming `Nudos de fantasía` and `Faros antiguos`; one HONOR naming `Nudos de fantasía` |
| `master-guides--guia-mayor-avanzado` | `numeral` null: one FREE, one PROGRAM; «I»: one FREE |
| `master-guides--guia-mayor-instructor` | An `intro` of two lines; `numeral` null: one FREE, one PROGRAM |
| `youth-leader--lider-juvenil` | BASIC: two sections without numeral (1 and 2 FREE). SEMINARS: numeral «1» two FREE, «2» empty, «3» one FREE |
| the 8 skipped ones | one level with `sections: []` |

That is 38 requirements to write (32 from the source and 6 «Base») in 23 sections.

- [ ] **Step 1: Write the 18 fixtures, `tests/iad_helpers.py` and the failing tests**

```python
def test_the_table_is_the_one_of_the_design():
    assert [(s.ministry, s.slug, s.kind, s.issuer_level, s.sort_order, s.code) for s in importer.PROGRAMS] == EXPECTED
    # EXPECTED: the 16 rows of the table above, literally
    assert len({s.file for s in importer.PROGRAMS}) == 10 and len(importer.SKIPPED) == 8

def test_labels_with_and_without_numeral_and_seminars():
    assert labels("amigo") == ["I.1", "I.2", "II.1", "II.2", "II.3", "III.1"]
    assert labels("amigo-de-la-naturaleza") == ["Base", "I.1", "III.1"]      # II is empty: skipped, III keeps its numeral
    assert labels("viajero-al-aire-libre") == ["Base", "1.1"]
    assert labels("guia-mayor-avanzado") == ["1.1", "1.2", "I.1"]
    assert labels("lider-juvenil") == ["1.1", "2.1", "2.2", "S1.1", "S1.2", "S3.1"]

def test_nested_options_become_lettered_and_indented_lines():
    assert importer.describe({"text": "T", "options": [
        {"position": 1, "text": "o1", "options": [
            {"position": 1, "text": "n1", "options": [{"position": 1, "text": "m1"}, {"position": 2, "text": "m2"}]},
            {"position": 2, "text": "n2"}]},
        {"position": 2, "text": "o2"}]}) == "T\na. o1\n    n1\n      m1\n      m2\n    n2\nb. o2"

def test_every_stored_text_is_the_source_word_for_word():
    # For every requirement of every loaded file: walk the SOURCE json here, in the test (text, then
    # options depth first), and compare with the stored lines after removing `^[a-z]\. ` from the
    # unindented lines below the first and the leading spaces from the rest.
    # The stored requirements are those of build() without the ones whose source is BASE_SOURCE.
    assert stripped_lines == source_texts and compared == 32

def test_the_advanced_class_asks_for_its_basic_first():
    first = program(built(), "amigo-de-la-naturaleza").requirements[0]
    assert (first.position, first.label, first.text) == (1, "Base", "Haber completado la clase de Amigo.")
    assert (first.program_slug, first.source, first.source_url, first.license) == ("amigo", "adventist.club", None, None)
    assert sum(r.label == "Base" for p in built() for r in p.requirements) == 6

def test_the_only_program_link_of_the_source_is_guia_mayor():
    linked = {(p.spec.slug, r.label): r.program_slug for p in built() for r in p.requirements
              if r.program_slug and r.label != "Base"}
    assert linked == {("guia-mayor-avanzado", "1.2"): "guia-mayor"}

def test_the_intro_is_the_description_and_absent_means_none():
    # viajero-al-aire-libre, guia-de-vida-primitiva and guia-mayor-instructor equal their fixture's intro; amigo is None

def test_which_honors_may_be_linked():
    # honor_candidate on hand-made Requirement objects: one name → (name, None); app_kind FREE with one
    # name, two names, quantity 2, choose set → (None, the exact reason above); no names → (None, None)

@pytest.mark.parametrize("change", [...])   # each: a tmp_path copy of the fixtures with ONE change
def test_validation_stops_on(change, tmp_path): ...
    # an empty text; a line break in an option; a trailing space; a fourth level of options;
    # 27 first-level options; a gap in the positions; the linked 1.2 no longer PROGRAM

def test_the_folder_must_be_exactly_the_known_files(tmp_path):
    # one file missing → ImportError_ naming it; one extra `pathfinders--nuevo.json` → naming it;
    # a level `EXTRA` in a loaded file → naming file and level

def test_without_a_database_it_validates_and_says_what_it_would_write(monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    importer.main(["--data-dir", str(FIXTURES)])
    out = capsys.readouterr().out
    assert "16 programas, 23 secciones, 38 requisitos" in out
    assert "pathfinders/amigo: 3 secciones, 6 requisitos" in out
    assert all(stem in out and reason in out for stem, reason in importer.SKIPPED.items())
    assert "Sin DATABASE_URL" in out

def test_the_data_dir_is_mandatory():
    with pytest.raises(SystemExit): importer.main([])

def test_this_sprint_adds_no_file_to_the_public_data_folders():
    assert _tree() == DATA_TREE
```

`_tree()`: for `data` and `migrations/data` under `backend/`, every folder that has files → `(how many, first 16 hex of sha256 of the sorted names joined with "\n")`, ignoring names that start with a dot. A comment says that a later sprint which adds a file on purpose updates its line. The value at the start of this branch:

```python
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
```

- [ ] **Step 2: Run them and see them fail**

Run: `PYTEST tests/test_iad_curriculum_source.py -q`
Expected: a collection error, because the importer does not exist.

- [ ] **Step 3: Write the importer's pure layer and `main`**

`main` takes `--data-dir` (required, no default), prints one line per program, the skipped files with their reason and the totals line, and turns `ImportError_` into `sys.exit(f"ERROR: {exc}")`. The module docstring says what the script does, that the texts are not in this repository, and the rules above. Without `DATABASE_URL` it ends with «Sin DATABASE_URL: solo se validaron los datos.»

- [ ] **Step 4: Run them and see them pass**

Run: `PYTEST tests/test_iad_curriculum_source.py -q`
Expected: all pass, none skipped.

- [ ] **Step 5: Commit**

```bash
git add migrations/import_iad_curriculum.py tests/iad_helpers.py tests/test_iad_curriculum_source.py tests/data/iad_curriculum tests/data/README.md
git commit -m "feat(clases): el importador de la Interamericana lee, valida y compone los requisitos"
```

---

### Task 2: Writing drafts in place, and the report

**Files:**
- Modify: `backend/migrations/import_iad_curriculum.py`
- Modify: `backend/tests/iad_helpers.py`
- Test: `backend/tests/test_iad_curriculum_import.py`

**Interfaces:**
- Consumes (Task 1, same module): `Spec`, `Requirement`, `Section`, `Program(spec, description, source_url, sections)` with `.requirements`; `load(data_dir)`, `build(data)`, `honor_candidate(requirement) -> (name | None, reason | None)`; the constants `IMPORTER`, `AUDIT_ACTION`, `AUTHORITY`, `SOURCE`, `LICENSE`, `LOCALE`, `HONOR_MINISTRY`. In `tests/iad_helpers.py`: `importer`, `FIXTURES`, `built()`, `program(programs, slug)`.
- Produces:

```python
class Statement(NamedTuple):  sql: str; params: tuple          # always executed with params: `%%` is a literal %
@dataclass
class Plan:  statements: list[Statement]; report: dict; found: list[dict]
    # found: one per program, in order: {"ministry_id", "ministry", "slug", "id", "status", "updated_at",
    #        "action", "targets"}; id/status/updated_at are what the database had (None if it did not exist);
    #        targets: {"honors": set[uuid], "programs": set[uuid]} that its requirements point at

def connect(url: str)                                          # as in import_adventurer_classes.py
def normalise(name: str) -> str                                # no case, no accents, single spaces
def section_id(program_id, slug) -> uuid.UUID                  # md5(f"{program_id}:section:{slug}")
def requirement_id(program_id, position) -> uuid.UUID          # md5(f"{program_id}:requirement:{position}")
def plan(conn, programs: list[Program], *, operator: str | None = None, prefix: str = "") -> Plan   # only reads
def run(conn, programs: list[Program], *, operator: str | None = None, prefix: str = "") -> dict
    # plan() + execute its statements in the caller's transaction; returns plan.report
```

- `report`: `{"created": int, "updated": int, "unchanged": int, "skipped_not_draft": [str], "programs": [...]}`; each of `programs`: `{"ministry", "slug", "action", "sections", "requirements", "kinds": {"FREE": n, "HONOR": n, "PROGRAM": n}, "honors_not_linked": [{"label", "honors": [str], "reason"}]}`, with `action` one of `created`, `updated`, `unchanged`, `skipped`.
- Test helpers added to `tests/iad_helpers.py`: `seed_honors(prefix)`, `load_drafts(factory, label, **kwargs) -> tuple[str, dict]` (runs `run` with `built()`, `prefix=f"{factory.prefix}-{label}"`, `operator=factory.email("importer")`, commits, returns prefix and report), `snapshot(prefix) -> list[tuple]`.

**Rules:**

- `prefix` exists for the tests, as in `import_adventurer_classes.py`: it tags program slugs and codes (`{prefix}-…`) and names (`{prefix} …`), and the honor name that is looked up (`{prefix} …`). The «Base» text uses the untagged name.
- A ministry of the table that does not exist → `ImportError_`; nothing is created.
- Look up a program by (ministry, `slug` or `slug-vN`), highest version. Not DRAFT → `skipped`, `skipped_not_draft` gets `f"{slug} ({status})"`, no statement; its id still serves as a target.
- New: the id is generated in Python (`uuid.uuid4()`), version 1, DRAFT, `code` from the table. Existing DRAFT: same id, `code`, `image_url` and `version` untouched, everything else overwritten (`name`, `kind`, `description` even when it becomes NULL, `sort_order`, `authority`, `issuer_level`, `source`, `source_url`, `license`, `updated_at`), sections and `program_translations` deleted and written again.
- Rows written: `programs`, `program_translations`, `program_sections`, `program_section_translations`, `program_requirements`, `program_requirement_texts`, all with locale `es` only, and one `audit_log` row as in `import_adventurer_classes.py` (`metadata_json` with `importer`, `slug`, `content_hash`, `requirements`).
- Kind: `program_slug` set → PROGRAM with that program's id (every target is earlier in `PROGRAMS`); an honor that resolves → HONOR; otherwise FREE. `evidence_required` is true for HONOR and PROGRAM. No HOURS row, ever.
- An honor resolves when `honor_candidate` gives a name and exactly one PUBLISHED honor of `pathfinders` has that normalised name, whatever ministry the program is of. Otherwise the reason is «no está en el catálogo», «no está publicada» or `f"hay {n} publicadas con ese nombre"`.
- `honors_not_linked` lists every requirement that names an honor and is not HONOR in the database, in order.
- Hash: sha256 of the sorted-keys JSON of everything written except `code`, `image_url` and ids of rows of its own, **including each requirement's kind and target id**.
- `unchanged`: the most recent `PROGRAM_IMPORT` row of that program, of **any** importer, is of this one and has this hash. (`import_ay_classes.py` writes its row with `metadata_json` NULL: that counts as another importer.)

- [ ] **Step 1: Write the failing tests**

The local test database may lack the `youth` ministry. A module-scoped **autouse** fixture inserts it if missing (`status` `active`) and, only if it did, deletes it at the end; autouse makes it start before `factory` and finish after its cleanup. `factory = module_factory("iad")`; every test uses its own `label` of at most 8 characters (`code` is varchar(40)). `seed_honors(prefix)` creates in `pathfinders`, all PUBLISHED, one honor named `f"{prefix} NUDOS  de Fantasia"` (different case, accents and spaces on purpose) and two named `f"{prefix} Cometas de papel"` with different slugs.

```python
@requires_db
async def test_it_creates_drafts_with_the_kinds_the_database_allows(factory):
    # report["created"] == 16; the sum of requirements is 38 and of kinds {"FREE": 29, "HONOR": 2, "PROGRAM": 7}
    # every program: DRAFT, version 1, authority IAD, source mundoja.org, LICENSE, its source_url,
    #   its code f"{prefix}-{spec.code}", name f"{prefix} {spec.name}", sort_order and issuer_level of the table
    # amigo II.1 → HONOR, evidence_required, target = the seeded honor; amigo III.1 (hours) → FREE, no evidence
    # guia-mayor I.3 (master-guides) → HONOR with the same pathfinders honor
    # `Base` of amigo-de-la-naturaleza → PROGRAM, evidence_required, target = the id of amigo
    # guia-mayor-avanzado 1.2 → PROGRAM → guia-mayor; every requirement and section has exactly one text, locale es
    # amigo I.2 stored text == the fixture's text

async def test_the_report_says_which_honors_were_not_linked_and_why(factory):
    # exactly three: amigo II.2 «hay 2 publicadas con ese nombre»; amigo II.3 «no está en el catálogo»;
    # guia-mayor I.2 «nombra varias especialidades» with both names
    # a second run after inserting a DRAFT honor f"{prefix} Faros antiguos": II.3 now says «no está publicada»

async def test_a_second_run_writes_nothing(factory):
    # unchanged == 16, plan(...).statements == [], snapshot identical, no new audit row

async def test_a_foreign_draft_is_rewritten_in_place(factory):
    # before: insert by hand a DRAFT `{prefix}-amigo` (code f"{prefix}-VIEJO", authority NAD, an image_url, a
    # description) with one section, one requirement and texts and translations in en and es
    # after: same id, code and image_url; authority IAD; description NULL; no `en` row in any of the three text tables;
    # the old section is gone; report action "updated"; the others "created"

async def test_another_importer_in_between_forces_a_rewrite(factory):
    # after a load, insert a PROGRAM_IMPORT row for amigo with metadata_json NULL, created_at one second later,
    # user_email factory.email("otro") → next run: updated == 1, unchanged == 15

async def test_a_new_homonym_unlinks_on_the_next_run(factory):
    # after a load, insert a second PUBLISHED honor with the normalised name of the linked one →
    # next run: amigo and guia-mayor updated, both requirements FREE and listed as not linked

async def test_a_published_or_archived_program_is_never_touched(factory):
    # publish companero and archive explorador by SQL, change both texts in a copy of the data →
    # both in skipped_not_draft with their status, their rows identical, `Base` of both advanced still points at them

async def test_a_missing_ministry_stops_everything(factory):
    # programs whose spec.ministry is replaced by "no-existe" (dataclasses.replace) → ImportError_, no program with the prefix

def test_the_command_line_is_a_rehearsal_by_default(monkeypatch, capsys):
    # DATABASE_URL = TEST_DATABASE_URL; main(["--data-dir", FIXTURES]) → «SIMULACRO: nada se ha escrito (ROLLBACK)»,
    # and the number of rows of programs and audit_log is the same before and after
```

- [ ] **Step 2: Run them and see them fail**

Run: `PYTEST tests/test_iad_curriculum_import.py -q`
Expected: FAIL, `module has no attribute 'run'`.

- [ ] **Step 3: Implement `plan`, `run` and the command line**

`main` gains a mutually exclusive `--dry-run` (default) / `--commit`, and `--operator` (default `$USER`). With `DATABASE_URL`: one transaction, then per program one line (`ministry/slug: action, n secciones, n requisitos, kinds`) followed by its honors not linked (label, names, reason), then the totals; commit or rollback. `--commit` without `DATABASE_URL` → `sys.exit("Set DATABASE_URL")`.

- [ ] **Step 4: Run them and see them pass**

Run: `PYTEST tests/test_iad_curriculum_source.py tests/test_iad_curriculum_import.py -q`
Expected: all pass, none skipped.

- [ ] **Step 5: Commit**

```bash
git add migrations/import_iad_curriculum.py tests/iad_helpers.py tests/test_iad_curriculum_import.py
git commit -m "feat(clases): la carga reescribe borradores en su sitio y dice qué especialidades no enlazó"
```

---

### Task 3: Publishing, and what the API does with these programs

**Files:**
- Modify: `backend/migrations/import_iad_curriculum.py`
- Test: `backend/tests/test_iad_curriculum_import.py`

**Interfaces:**
- Consumes: `plan(conn, programs, *, operator=None, prefix="") -> Plan(statements, report, found)`, `run(...) -> report`, `Statement(sql, params)` (Task 2); in the tests `load_drafts(factory, label, **kwargs) -> (prefix, report)`, `seed_honors(prefix)`, `snapshot(prefix)`, `built()`, `importer`.
- Produces: `plan` and `run` accept `publish: bool = False`; `report["published"]: int` (always present). `main` accepts `--publish`.

**Rules:** `--publish` publishes, in table order, every program of the table that is DRAFT after the load, changed or not. The checks are those of `app/services/programs.py::publish`: it has requirements, every target honor is PUBLISHED, every target program is PUBLISHED or is published earlier in the same run. A failed check raises `ImportError_` naming slug and label (`"{slug}: no se puede publicar: {label}: el programa de destino no está publicado"`), before any statement runs. Each writes `status`, `published_at`, `updated_at` and a `PROGRAM_PUBLISH` audit row with `importer`, `slug`, `version`, `authority`, `requirements`.

- [ ] **Step 1: Write the failing tests** (the API ones may already pass: they pin today's behaviour, D5 and D6)

```python
async def test_publish_publishes_basics_and_advanced_together(factory):
    # load_drafts(..., publish=True): published == 16, all PUBLISHED with published_at, 16 PROGRAM_PUBLISH rows
    # again: published == 0, 16 skipped

async def test_a_published_basic_is_skipped_and_its_advanced_still_points_at_it(factory):
    # publish amigo by SQL; load with publish=True: amigo skipped, amigo-de-la-naturaleza published, target = amigo's id

async def test_publish_stops_when_a_target_cannot_be_published(factory):
    # load; archive guia-mayor by SQL; run(publish=True) → ImportError_ matching "guia-mayor-avanzado.*1.2";
    # after rollback every other program is still DRAFT

async def test_the_route_applies_the_same_checks(client, factory):
    # drafts; a MASTER_GC posts /programs/{id}/publish: the advanced → 409 whose detail has «Base»;
    # amigo → 200; then the advanced → 200; guia-mayor (its honor is of pathfinders) → 200

async def test_another_language_gets_the_spanish_text(client, factory):
    # published; for locale in ("en", "pt-BR"): the list of `pathfinders` has the program with its Spanish name and
    # requirement_count 6; the detail has locale "es", Spanish section names, and descriptions == the stored ones

async def test_a_master_guide_requirement_is_completed_by_a_pathfinder_honor(client, factory, ...):
    # a member already certified in the seeded honor enrolls in guia-mayor → label I.3 is COMPLETE, completed_via HONOR
    # (`_certified_honor`, `_enroll_program`, the `world` and `issuer` fixtures of tests/test_activity.py are the model;
    #  the seeded honor needs one theoretical `honor_requirements` row to be earned)

async def test_a_class_can_be_finished_by_signing(client, factory, ...):
    # member certified in the honor, enrolled in amigo; submit with a member_note and COMPLETE review of the other five,
    # hours included → the enrollment is READY
```

- [ ] **Step 2: Run them and see the publish ones fail**

Run: `PYTEST tests/test_iad_curriculum_import.py -q -k "publish or route or language or completed or signing"`
Expected: the first three FAIL (`unexpected keyword argument 'publish'`). If a test of the API itself fails, stop and report it: the design says no API code needs to change.

- [ ] **Step 3: Implement `publish` in `plan` and `--publish` in `main`**

After a `--commit` without `--publish`, `main` says «Entran como BORRADOR: publicarlas lo decide el propietario.»

- [ ] **Step 4: Run them and see them pass**

Run: `PYTEST tests/test_iad_curriculum_import.py -q`
Expected: all pass, none skipped.

- [ ] **Step 5: Commit**

```bash
git add migrations/import_iad_curriculum.py tests/test_iad_curriculum_import.py
git commit -m "feat(clases): --publish con las comprobaciones de la ruta, y pruebas de idioma y de especialidad de otro ministerio"
```

---

### Task 4: The same change as a SQL file

**Files:**
- Modify: `backend/migrations/import_iad_curriculum.py`
- Test: `backend/tests/test_iad_curriculum_import.py`

**Interfaces:**
- Consumes: `plan(conn, programs, *, publish=False, operator=None, prefix="") -> Plan`; `Plan.statements: list[Statement(sql, params)]`; `Plan.found`: one dict per program with `ministry_id, ministry, slug, id, status, updated_at` (as read; `id`, `status`, `updated_at` None if it did not exist), `action` and `targets {"honors": set[uuid], "programs": set[uuid]}`; test helpers `load_drafts`, `seed_honors`, `snapshot(prefix)`, `built()`.
- Produces: `render_sql(conn, plan: Plan) -> str`; `write_sql(path: pathlib.Path, sql: str) -> None`. `main` accepts `--sql-out FILE`, exclusive with `--dry-run` and `--commit`, combinable with `--publish`.

**Rules:**

- The file is `BEGIN;`, one guard block, the plan's statements in order, `COMMIT;`. Plain SQL, no `psql` meta-commands. Values are rendered with `psycopg.ClientCursor(conn).mogrify`; there is no second way to build a statement.
- The guard is one `DO $guarda$ … $guarda$;` that raises when the database is not the one the plan was computed on. For each program with statements: if it existed, the highest version of its slug family has that `id`, `status` and `updated_at`; if not, no row of the family exists. For each target honor: it is PUBLISHED. For each target program that the plan does not write: same `status`.
- The connected database is never written: compute, then rollback.
- `write_sql` refuses (`ImportError_`) a path inside a copy of the API repository: any parent folder of the resolved path that contains `backend/migrations/012_programs.sql`. `main` checks it before connecting.

- [ ] **Step 1: Write the failing tests**

```python
async def test_the_sql_file_leaves_what_commit_leaves(factory):
    # label "sqla": render_sql on a connection that is then rolled back; no program with the prefix exists yet;
    # execute the text on an autocommit connection (conn.execute(sql) without params)
    # label "sqlb": load_drafts. The snapshots are equal once each prefix is removed and ids are replaced by slugs and
    # labels (texts included: amigo I.2 has ', %, \ and ñ); then run() on "sqla" → unchanged == 16

async def test_the_sql_file_can_publish(factory):          # plan(publish=True) → after applying, 16 PUBLISHED

async def test_the_sql_file_is_one_transaction(factory):
    # starts with BEGIN;, ends with COMMIT;, one of each; no line starts with a backslash

@pytest.mark.parametrize("change", ["publicado", "reescrito", "creado", "especialidad"])
async def test_a_stale_sql_file_writes_nothing(factory, change):
    # render, then: publish amigo / touch updated_at of amigo / create amigo by hand (when the plan was for an empty
    # catalogue) / archive the target honor → applying raises, and after ROLLBACK the snapshot is the one of before

def test_the_file_is_not_written_inside_the_repository():
    # write_sql(BACKEND_DIR / "migrations" / "x.sql", "") → ImportError_, no file; write_sql(tmp_path / "x.sql", …) writes it
```

- [ ] **Step 2: Run them and see them fail**

Run: `PYTEST tests/test_iad_curriculum_import.py -q -k "sql or file"`
Expected: FAIL, `module has no attribute 'render_sql'`.

- [ ] **Step 3: Implement `render_sql`, `write_sql` and `--sql-out`**

`main` prints the same report as a rehearsal, the path, the number of statements, and «Lleva los textos del currículo: no lo guardes en un repositorio público.» A plan without statements writes no file and says so.

- [ ] **Step 4: Run them and see them pass**

Run: `PYTEST tests/test_iad_curriculum_import.py -q`
Expected: all pass, none skipped.

- [ ] **Step 5: Commit**

```bash
git add migrations/import_iad_curriculum.py tests/test_iad_curriculum_import.py
git commit -m "feat(clases): --sql-out escribe la misma carga como una transacción con guarda"
```

---

### Task 5: `--check`: what is stored against the source

**Files:**
- Modify: `backend/migrations/import_iad_curriculum.py`
- Test: `backend/tests/test_iad_curriculum_import.py`

**Interfaces:**
- Consumes: `Program`, `Requirement` (`position, label, text, source, program_slug`), `Spec.base`, `BASE_LABEL` = `Base`, `BASE_SOURCE` = `adventist.club` (Task 1); `connect(url)` (Task 2); test helpers `load_drafts(factory, label, **kwargs) -> (prefix, report)`, `built()`.
- Produces: `check(conn, programs: list[Program], *, prefix: str = "") -> list[str]`: the differences, one line each, empty when there are none. `main` accepts `--check`, exclusive with the other three modes; with `--publish` it is an argument error.

**Rules:**

- For each program, the highest version of its slug family, **whatever its status** (it must still work after publishing). Compared: it exists; `authority`; `description`; the sections in order (position, slug, name); the requirements in order (position, label, section) and the sha256 of each `es` text; no other locale in the three text tables. `kind` and targets are not compared, because they depend on the honor catalogue.
- The «Base» row is taken out of the text comparison only when **all** of this holds: the program's spec has a `base`; it is position 1; its label is `Base`; its text's source is `adventist.club`; its kind is PROGRAM and its target is the basic class of that spec; its text is exactly the fixed sentence. Any other row that the source does not have, or a missing «Base», is a difference.
- A line names slug, label and what differs, with the first 12 characters of both hashes; never a text.
- `main --check`: prints «Sin diferencias: 16 programas, n requisitos de la fuente y 6 «Base».» and exits 0; or prints the lines and exits 1. It never writes.

- [ ] **Step 1: Write the failing tests**

```python
async def test_check_passes_after_a_load_and_after_publishing(factory):      # [] both times

@pytest.mark.parametrize("change, expected", [...])
async def test_check_sees_every_difference(factory, change, expected):
    # after a load, one UPDATE/INSERT/DELETE each; exactly one line, containing `expected`, and never the text:
    # a text of amigo I.1 changed by one letter → "amigo I.1"; a requirement deleted → its label; an extra requirement →
    # its label; a section renamed → its slug; an `en` text added → "en"; description of viajero-al-aire-libre emptied

async def test_the_base_row_is_exempt_by_rule(factory):
    # each of these gives a difference on `Base`: its text changed; its target changed to another program; its source
    # changed; the row deleted; a row labelled `Base` with the same sentence added to a basic class

async def test_check_reports_a_catalogue_that_was_never_loaded(factory):     # 16 lines, one per program

def test_the_check_command_exits_with_an_error_when_something_differs(monkeypatch, capsys):
    # main([... "--check"]) against the test database, where these classes are not loaded → SystemExit with code 1
```

- [ ] **Step 2: Run them and see them fail**

Run: `PYTEST tests/test_iad_curriculum_import.py -q -k check`
Expected: FAIL, `module has no attribute 'check'`.

- [ ] **Step 3: Implement `check` and `--check`**

- [ ] **Step 4: Run them and see them pass**

Run: `PYTEST tests/test_iad_curriculum_source.py tests/test_iad_curriculum_import.py -q`
Expected: all pass, none skipped.

- [ ] **Step 5: Commit**

```bash
git add migrations/import_iad_curriculum.py tests/test_iad_curriculum_import.py
git commit -m "feat(clases): --check compara lo guardado con la fuente, requisito por requisito"
```

---

### Task 6: The brake in the other division's importer

**Files:**
- Modify: `backend/migrations/import_ay_classes.py` (`_program_sql`, and the rules of the docstring)
- Test: `backend/tests/test_ay_classes_import.py`

**Interfaces:**
- Consumes: nothing from other tasks. The new importer marks its programs with `programs.authority = 'IAD'`; that column is the whole contract.
- Produces: nothing other tasks call.

- [ ] **Step 1: Write the failing test**

```python
@requires_db
async def test_the_importer_never_rewrites_a_draft_of_the_inter_american_division(factory):
    data = await _prefixed(factory, "iad")
    slug = f"{factory.prefix}-iad-amigo"
    sql = importer.build_sql(data, factory.email("importer"))
    importer.execute(sql, TEST_DATABASE_URL)
    # UPDATE programs SET authority = 'IAD' WHERE slug = slug
    before = await _snapshot([slug])
    notices, _ = importer.execute(sql, TEST_DATABASE_URL)
    assert any(n.startswith(f"{slug}: es de la División Interamericana (IAD) y no se toca") for n in notices)
    assert await _snapshot([slug]) == before
    # its authority is still IAD, it has no new PROGRAM_IMPORT row, and the other programs were «updated_draft»
```

- [ ] **Step 2: Run it and see it fail**

Run: `PYTEST tests/test_ay_classes_import.py -q`
Expected: the new test FAILS (no such notice); the others pass.

- [ ] **Step 3: Add the brake**

In the program's `DO` block, read `authority` with `id` and `status`; after the «no es DRAFT» exit, a program that exists with `authority = 'IAD'` raises that NOTICE and returns. One line in the docstring's rules says so, and why.

- [ ] **Step 4: Run it and see it pass**

Run: `PYTEST tests/test_ay_classes_import.py -q`
Expected: all pass, none skipped.

- [ ] **Step 5: Commit**

```bash
git add migrations/import_ay_classes.py tests/test_ay_classes_import.py
git commit -m "fix(clases): el importador de la otra división no reescribe un programa de la Interamericana"
```

---

### Task 7: Rehearsal with the real source, and ESTADO

**Files:**
- Modify: `docs/ESTADO.md` (a section «Clases cargadas (importador) — listo, sin cargar en producción», before «Pendiente — backend»)
- No code. If the rehearsal finds a defect, report it and stop: the fix belongs to the task that owns the code.

**Interfaces:**
- Consumes the finished command:

```
DATABASE_URL=… .venv/bin/python migrations/import_iad_curriculum.py --data-dir <DATA_DIR>
    [--dry-run | --commit | --sql-out FILE | --check] [--publish] [--operator WHO]
```

- `<DATA_DIR>` (the real source, in the private web repository) and `<SCRATCH>` (your scratchpad) are given in your brief. Write both literally in the shell. Neither path, nor any text of the source, goes into the repository or a commit message.
- Produces: the counts, in your task report only.

- [ ] **Step 1: Validate the real source without a database**

Run: `env -u DATABASE_URL .venv/bin/python migrations/import_iad_curriculum.py --data-dir <DATA_DIR>`
Expected: «16 programas», 95 secciones, 269 requisitos (263 of the source and 6 «Base»), and the 8 skipped files with their reasons.

- [ ] **Step 2: Build a throwaway database that resembles production**

The test database `pruebas` has neither the honor catalogue nor `youth`. In the same local container, with literal names:

```bash
psql postgresql://test@127.0.0.1:55432/postgres -v ON_ERROR_STOP=1 -c "CREATE DATABASE clases_ensayo TEMPLATE pruebas"
psql postgresql://test@127.0.0.1:55432/clases_ensayo -v ON_ERROR_STOP=1 \
  -c "INSERT INTO ministries (id, slug, name, status) SELECT gen_random_uuid(), 'youth', 'Youth', 'active' WHERE NOT EXISTS (SELECT 1 FROM ministries WHERE slug = 'youth')" \
  -c "CREATE UNIQUE INDEX honors_ensayo_slug ON honors (ministry_id, slug)"
```

Then, with `DATABASE_URL=postgresql://test@127.0.0.1:55432/clases_ensayo` and in this order: `import_honor_catalog.py migrations/data/honors_pathfinders_es.json --commit`; `import_ay_classes.py --commit --operator ensayo@example.com --sql-out <SCRATCH>/ay.sql` (without `--sql-out` it writes into your home folder); `import_adventurer_awards.py --commit --publish`; `import_adventurer_classes.py --commit --publish`; `import_master_guide_catalog.py --commit`.
Expected: 13 drafts of the other division, 6 published Adventurer classes, 5 `emc-*` and 2 `ejemplo-*` drafts.

- [ ] **Step 3: Rehearse and record the counts**

Run the importer with no mode (rehearsal).
Expected: 13 `updated`, 3 `created`, and:

| Program | Sections | Requirements | FREE / HONOR / PROGRAM |
| --- | --- | --- | --- |
| `amigo` | 7 | 26 | 25 / 1 / 0 |
| `companero` | 7 | 23 | 22 / 1 / 0 |
| `explorador` | 7 | 22 | 22 / 0 / 0 |
| `orientador` | 8 | 21 | 21 / 0 / 0 |
| `viajero` | 8 | 22 | 22 / 0 / 0 |
| `guia` | 8 | 22 | 22 / 0 / 0 |
| `amigo-de-la-naturaleza` | 7 | 10 | 9 / 0 / 1 |
| `companero-de-excursionismo` | 7 | 11 | 10 / 0 / 1 |
| `explorador-de-campo-y-bosque` | 7 | 10 | 9 / 0 / 1 |
| `orientador-de-nuevas-fronteras` | 5 | 8 | 6 / 1 / 1 |
| `viajero-al-aire-libre` | 1 | 3 | 2 / 0 / 1 |
| `guia-de-vida-primitiva` | 1 | 4 | 3 / 0 / 1 |
| `guia-mayor` | 7 | 29 | 29 / 0 / 0 |
| `guia-mayor-avanzado` | 4 | 14 | 13 / 0 / 1 |
| `guia-mayor-instructor` | 3 | 7 | 7 / 0 / 0 |
| `lider-juvenil` | 8 | 37 | 37 / 0 / 0 |

The three HONOR are Natación I, Natación II and Orientación, and 8 requirements are listed as not linked. Copy the real numbers and that list (labels, honor names, reasons) into the task report. A different number is a finding, not something to adjust.

- [ ] **Step 4: Apply it through the SQL file and check it**

1. Save, for the 13 programs that must not change (`adventurers`, `emc-*`, `ejemplo-*`), one md5 per table over their rows ordered by id: `programs`, `program_translations`, `program_sections`, `program_section_translations`, `program_requirements`, `program_requirement_texts`. Save also `slug → id, code` of the 13 drafts.
2. `--sql-out <SCRATCH>/clases.sql`, then `psql postgresql://test@127.0.0.1:55432/clases_ensayo -v ON_ERROR_STOP=1 -f <SCRATCH>/clases.sql`.
3. `--check` → exit 0, «Sin diferencias».
4. `--commit` → `unchanged` 16, nothing written.
5. The md5s are the same, and so are the 13 ids and codes.
6. `import_ay_classes.py --commit --operator ensayo@example.com --sql-out <SCRATCH>/ay.sql` → 13 notices of the brake; `--check` still passes.
7. `--publish --commit` → 16 published; `--check` still passes.

- [ ] **Step 5: Remove the throwaway database and the files with texts**

```bash
psql postgresql://test@127.0.0.1:55432/postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE clases_ensayo"
rm <SCRATCH>/clases.sql <SCRATCH>/ay.sql
```

Leave the container running.

- [ ] **Step 6: Write the section of `docs/ESTADO.md`**

In Spanish, in the shape of its neighbours (spec and plan first), without counts that a reader could take for what is in production. It says:

- What it does: the 16 programs by ministry, only drafts, in place; what it never touches; where the texts live and why they are not here.
- How it is run: validation, rehearsal, `--commit`, `--publish`, `--sql-out` (computed on a copy of production; the guard; the file carries the texts) and `--check` (exits 1 if anything differs; what the «Base» row is).
- How it stores a requirement: labels, options as lines, which honors are linked and that hours are FREE, with the reason.
- The brake in `import_ay_classes.py`.
- Not verified: nothing is loaded in production; the rehearsal ran on a local database made with this repository's importers, not on a copy of production; `kind` and targets are not part of `--check`.
- The owner's: the division's permission for the texts, publishing in production, and whether service hours should count by themselves.

- [ ] **Step 7: Run the whole suite and check what the branch adds**

Run: `PYTEST -q`
Expected: only `tests/test_boot.py` fails; none of the new tests is skipped.
Run: `git status --short` and `git diff --stat fe8eddf..HEAD -- backend/data backend/migrations/data`
Expected: only `docs/ESTADO.md` is pending; the second prints nothing.

- [ ] **Step 8: Commit**

```bash
git add ../docs/ESTADO.md
git commit -m "docs(estado): clases cargadas, cómo se corre el importador y qué queda por hacer"
```
