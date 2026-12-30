"""What the tests of migrations/import_iad_curriculum.py share: the importer and the invented source."""

import importlib.util
import pathlib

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
