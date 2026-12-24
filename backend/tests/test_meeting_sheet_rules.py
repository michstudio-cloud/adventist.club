"""The pure rules of the meeting sheet (no database)."""
import itertools

import pytest

from app.services import meeting_sheet


def _settings(*, points_enabled=True, punctuality=2, marks=None) -> dict:
    return {
        "points_enabled": points_enabled,
        "punctuality_points": punctuality,
        "marks": meeting_sheet.default_settings(False)["marks"] if marks is None else marks,
    }


def _mark(label: str, points: int = 1, *, key=None, requires=True, enabled=True) -> dict:
    mark = {"label": label, "points": points, "requires_attendance": requires, "enabled": enabled}
    if key is not None:
        mark["key"] = key
    return mark


def _keys():
    counter = itertools.count(1)
    return lambda: f"m-{next(counter):08x}"


def test_default_settings():
    settings = meeting_sheet.default_settings(False)
    assert settings["points_enabled"] is True and settings["punctuality_points"] == 2
    assert [mark["key"] for mark in settings["marks"]] == ["uniforme", "biblia", "cuota"]
    assert [(mark["points"], mark["requires_attendance"]) for mark in settings["marks"]] == [
        (2, True), (2, True), (0, False),
    ]
    assert all(mark["enabled"] for mark in settings["marks"])
    assert meeting_sheet.default_settings(True)["points_enabled"] is False


def test_validate_settings_limits():
    meeting_sheet.validate_settings(meeting_sheet.default_settings(False))
    over = [_mark("Uno", 6), _mark("Dos", 6)]
    with pytest.raises(ValueError, match="sheet_points_over_limit"):
        meeting_sheet.validate_settings(_settings(punctuality=10, marks=over))
    over[1]["enabled"] = False
    meeting_sheet.validate_settings(_settings(punctuality=10, marks=over))
    with pytest.raises(ValueError, match="sheet_too_many_marks"):
        meeting_sheet.validate_settings(_settings(marks=[_mark(f"M{i}", 0) for i in range(7)]))
    with pytest.raises(ValueError, match="sheet_duplicate_label"):
        meeting_sheet.validate_settings(_settings(marks=[_mark("Biblia"), _mark("biblia ")]))


def test_merge_marks():
    current = meeting_sheet.default_settings(False)["marks"]
    reserved = [dict(mark) for mark in current]

    with pytest.raises(ValueError, match="sheet_reserved_mark_missing"):
        meeting_sheet.merge_marks(current, reserved[:2], _keys())

    added = meeting_sheet.merge_marks(current, [*reserved, _mark("Cuaderno")], _keys())
    assert added[-1] == {
        "key": "m-00000001", "label": "Cuaderno", "points": 1,
        "requires_attendance": True, "enabled": True,
    }

    # A custom mark that does not come is removed; one that comes keeps its key.
    assert meeting_sheet.merge_marks(added, reserved, _keys()) == reserved
    assert meeting_sheet.merge_marks(added, added, _keys()) == added

    changed = [dict(mark) for mark in reserved]
    changed[0]["requires_attendance"] = False
    changed[2]["requires_attendance"] = True
    merged = meeting_sheet.merge_marks(current, changed, _keys())
    assert [mark["requires_attendance"] for mark in merged] == [True, True, False]

    with pytest.raises(ValueError, match="sheet_unknown_mark"):
        meeting_sheet.merge_marks(current, [*reserved, _mark("Otra", key="m-deadbeef")], _keys())


def test_freeze_keeps_only_enabled_marks():
    settings = meeting_sheet.default_settings(False)
    settings["marks"][1]["enabled"] = False
    assert meeting_sheet.freeze(settings) == {
        "v": 1, "legacy": False, "points_enabled": True, "punctuality_points": 2,
        "marks": [
            {"key": "uniforme", "label": "Uniforme", "points": 2, "requires_attendance": True},
            {"key": "cuota", "label": "Cuota", "points": 0, "requires_attendance": False},
        ],
    }
    # The settings themselves are left untouched.
    assert settings["marks"][0]["enabled"] is True


@pytest.mark.parametrize(
    "status, marks, expected",
    [
        ("PRESENT", ["uniforme", "biblia"], (["uniforme", "biblia"], 6, 4)),
        ("PRESENT", ["biblia", "uniforme"], (["uniforme", "biblia"], 6, 4)),
        ("LATE", ["uniforme"], (["uniforme"], 2, 2)),
        ("ABSENT", ["uniforme", "cuota"], (["cuota"], 0, 0)),
        ("JUSTIFIED", [], ([], 0, 0)),
    ],
)
def test_row_points(status, marks, expected):
    sheet = meeting_sheet.freeze(meeting_sheet.default_settings(False))
    assert meeting_sheet.row_points(sheet, status, marks) == expected


def test_row_points_without_points_and_on_a_legacy_sheet():
    off = meeting_sheet.freeze(meeting_sheet.default_settings(True))
    assert meeting_sheet.row_points(off, "PRESENT", ["uniforme"]) == (["uniforme"], 0, 0)
    assert meeting_sheet.row_points(meeting_sheet.LEGACY_SHEET, "PRESENT", []) == ([], 0, 0)
    with pytest.raises(KeyError, match="uniforme"):
        meeting_sheet.row_points(meeting_sheet.LEGACY_SHEET, "PRESENT", ["uniforme"])


def test_covered_categories():
    settings = meeting_sheet.default_settings(False)
    assert meeting_sheet.covered_categories(settings) == ["puntualidad", "uniforme"]

    settings["marks"][0]["enabled"] = False
    assert meeting_sheet.covered_categories(settings) == ["puntualidad"]

    settings["marks"][0].update(enabled=True, points=0)
    settings["punctuality_points"] = 0
    assert meeting_sheet.covered_categories(settings) == []

    # The uniform counts on its own, whatever punctuality is worth.
    settings["marks"][0]["points"] = 2
    assert meeting_sheet.covered_categories(settings) == ["uniforme"]

    assert meeting_sheet.covered_categories(meeting_sheet.default_settings(True)) == []


A, B, C = ("PRESENT", ["uniforme"]), ("LATE", []), ("ABSENT", ["cuota"])


@pytest.mark.parametrize(
    "current, wanted, base, has_base, expected",
    [
        (None, A, None, True, "apply"),
        # Already as asked: whatever the client was looking at.
        (A, A, A, True, "unchanged"),
        (A, A, B, True, "unchanged"),
        (A, A, None, True, "unchanged"),
        (A, A, None, False, "unchanged"),
        # Nobody touched the row since the client saw it.
        (B, A, B, True, "apply"),
        # Somebody did.
        (C, A, B, True, "conflict"),
        (B, A, None, True, "conflict"),
        (None, A, B, True, "conflict"),
        # The same status with other marks is another row.
        (("PRESENT", []), A, B, True, "conflict"),
        (("PRESENT", []), A, ("PRESENT", []), True, "apply"),
        # A client that keeps no base writes over whatever there is.
        (None, A, None, False, "apply"),
        (B, A, None, False, "apply"),
    ],
)
def test_decide(current, wanted, base, has_base, expected):
    def pair(entry):
        return None if entry is None else (entry[0], frozenset(entry[1]))

    assert meeting_sheet.decide(pair(current), pair(wanted), pair(base), has_base) == expected


def test_decide_ignores_the_order_of_the_marks():
    one = ("PRESENT", frozenset(["uniforme", "biblia"]))
    other = ("PRESENT", frozenset(["biblia", "uniforme"]))
    assert meeting_sheet.decide(one, other, None, True) == "unchanged"
    assert meeting_sheet.decide(one, ("LATE", frozenset()), other, True) == "apply"
