"""The surface-field registry's shared remap rules (surface_fields.py)."""

import numpy as np

from app.surface_fields import BELT_UNMARKED_YEARS, SURFACE_FIELDS, RemapClass, majority_history

NEVER = BELT_UNMARKED_YEARS


def test_belt_marks_remap_by_majority_and_default_to_never():
    spec = SURFACE_FIELDS["belt_formed_years"]
    assert spec.remap_class is RemapClass.MAJORITY_HISTORY
    assert spec.default == spec.sentinel == NEVER


def test_a_cell_is_marked_only_if_most_of_its_area_was_and_keeps_the_latest_date():
    # Cell 0: marked area 3 of 4. Cell 1: exactly half is not most. Cell 2: nothing maps to it.
    cell = np.array([0, 0, 0, 1, 1])
    values = np.array([1e8, 3e8, NEVER, 2e8, NEVER])
    weights = np.array([1.0, 2.0, 1.0, 1.0, 1.0])

    out = majority_history(cell, values, weights, 3, NEVER)

    np.testing.assert_array_equal(out, [3e8, NEVER, NEVER])


def test_an_existing_cells_own_mark_votes_with_its_area():
    cell = np.array([0, 1])
    values = np.array([NEVER, 5e8])
    weights = np.array([1.0, 1.0])
    own = np.array([1e8, 1e8])

    # Cell 0: its own mark outweighs the unmarked crust it takes in; cell 1 keeps the later
    # date of the two.
    out = majority_history(cell, values, weights, 2, NEVER, own, np.array([2.0, 1.0]))

    np.testing.assert_array_equal(out, [1e8, 5e8])


def test_volcano_marker_is_boolean_provenance_defaulting_false():
    spec = SURFACE_FIELDS["volcano_marker"]
    assert spec.dtype == bool
    assert spec.default is False
    assert spec.remap_class is RemapClass.BOOLEAN_PROVENANCE


def test_volcano_history_is_transferred_as_a_bitset_and_isolated_from_physics():
    from pathlib import Path

    spec = SURFACE_FIELDS["volcano_sources"]
    assert spec.dtype == np.uint8 and spec.default == 0 and spec.remap_class is RemapClass.BITSET
    app = Path(__file__).resolve().parents[1] / "app"
    for path in (app / "hydroclimate/volcanism.py", app / "rift_damage.py"):
        assert "volcano_sources" not in path.read_text()


def test_volcano_marker_is_isolated_from_physics_modules():
    """Structural guard (#1316): only the registry, the two producers, and presentation
    modules may reference `volcano_marker` in production code."""
    from pathlib import Path

    app_dir = Path(__file__).resolve().parents[1] / "app"
    allowed = {
        "surface_fields.py",
        "volcano_sources.py",
        "lithosphere_plate.py",
        "plumes.py",
        "plates.py",
        "main.py",
        "render_image.py",
        "cross_section.py",
    }
    offenders = []
    for path in sorted(app_dir.rglob("*.py")):
        rel = path.relative_to(app_dir).as_posix()
        if rel in allowed:
            continue
        if "volcano_marker" in path.read_text(encoding="utf-8"):
            offenders.append(rel)
    assert offenders == [], f"Unexpected volcano_marker references: {offenders}"
