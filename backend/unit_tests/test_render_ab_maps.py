"""Unit tests for bin/debug/render_ab_maps.py and bin/debug/image_sheet_lib.py (#1141)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from app import render_image

DEBUG_DIR = Path(__file__).resolve().parents[2] / "bin" / "debug"
if str(DEBUG_DIR) not in sys.path:
    sys.path.insert(0, str(DEBUG_DIR))


def _load_debug_module(name: str):
    path = DEBUG_DIR / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


sheet_lib = _load_debug_module("image_sheet_lib")
ab_maps = _load_debug_module("render_ab_maps")


def test_validate_views_accepts_render_image_views_and_rejects_typos():
    assert ab_maps.valid_views() == (*render_image.VIEWS, "plainCraton")
    assert ab_maps.validate_views(["plates", "wind", "craton", "plainCraton", "plates"]) == [
        "plates",
        "wind",
        "craton",
        "plainCraton",
    ]
    for bad in ("combined", "biome", "elevation", "biomes", "cratons", "nonexistentView"):
        with pytest.raises(ValueError, match="Unknown view"):
            ab_maps.validate_views([bad])


def test_changed_pixel_mask_detects_thresholded_differences():
    ctrl = Image.new("RGB", (20, 10), (40, 80, 120))
    same_mask, same_pct = ab_maps.changed_pixel_mask(ctrl, ctrl.copy(), threshold=8)
    assert same_pct == 0.0
    assert same_mask.size == (20, 10)

    # Small delta (<= threshold) stays 0%
    sub_thresh = ctrl.copy()
    arr = np.array(sub_thresh, dtype=np.uint8)
    arr[0:5, 0:10, 0] += 5
    _, sub_pct = ab_maps.changed_pixel_mask(ctrl, Image.fromarray(arr), threshold=8)
    assert sub_pct == 0.0

    # Above-threshold patch (25% of pixels) highlights at exact fraction
    arr[0:5, 0:10, 0] += 40
    diff_mask, diff_pct = ab_maps.changed_pixel_mask(ctrl, Image.fromarray(arr), threshold=8)
    assert diff_pct == pytest.approx(25.0)
    mask_arr = np.asarray(diff_mask)
    assert tuple(mask_arr[0, 0]) == tuple(ab_maps.CHANGED_HIGHLIGHT_RGB)
    assert tuple(mask_arr[9, 19]) != tuple(ab_maps.CHANGED_HIGHLIGHT_RGB)


def test_build_ab_sheet_and_compose_contact_sheet():
    ctrl = {"plates": Image.new("RGB", (120, 60), (20, 40, 60)), "wind": Image.new("RGB", (120, 60), (30, 90, 40))}
    exp = {"plates": Image.new("RGB", (120, 60), (20, 40, 60)), "wind": Image.new("RGB", (120, 60), (80, 90, 40))}
    sheet, pcts = ab_maps.build_ab_sheet(
        ctrl,
        exp,
        ["plates", "wind"],
        control_label="main",
        experiment_label="branch",
    )
    assert pcts["plates"] == 0.0
    assert pcts["wind"] == pytest.approx(100.0)
    expected_w = 3 * 120 + 4 * sheet_lib.GAP_PX
    expected_h = sheet_lib.LABEL_HEIGHT_PX + 2 * 60 + 3 * sheet_lib.GAP_PX
    assert sheet.size == (expected_w, expected_h)


@pytest.mark.parametrize(
    ("view_args", "expected_views"),
    [
        pytest.param([], ["plates"], id="omitted_view"),
        pytest.param(["--view", "wind", "--view", "precipitation"], ["wind", "precipitation"], id="explicit_views"),
    ],
)
def test_cli_renders_one_world_at_a_time_and_writes_png(tmp_path, monkeypatch, capsys, view_args, expected_views):
    ctrl_save = tmp_path / "ctrl.bloom"
    exp_save = tmp_path / "exp.bloom"
    ctrl_save.write_bytes(b"ctrl")
    exp_save.write_bytes(b"exp")
    out_png = tmp_path / "out" / "ab.png"

    events: list[str] = []

    def fake_load(path: Path):
        events.append(f"load:{path.name}")
        return {"name": path.name}

    def fake_render(world, view: str, _proj: str, _width: int) -> Image.Image:
        events.append(f"render:{world['name']}:{view}")
        color = (10, 20, 30) if world["name"] == "ctrl.bloom" else (100, 20, 30)
        return Image.new("RGB", (100, 50), color)

    monkeypatch.setattr(ab_maps, "load_world", fake_load)
    monkeypatch.setattr(ab_maps, "render_world_view", fake_render)

    rc = ab_maps.main(
        [
            "--control",
            str(ctrl_save),
            "--experiment",
            str(exp_save),
            "--out",
            str(out_png),
            *view_args,
        ]
    )
    assert rc == 0
    assert out_png.is_file()
    with Image.open(out_png) as img:
        assert img.format == "PNG"
    assert events == [
        "load:ctrl.bloom",
        *(f"render:ctrl.bloom:{view}" for view in expected_views),
        "load:exp.bloom",
        *(f"render:exp.bloom:{view}" for view in expected_views),
    ]
    out = capsys.readouterr().out
    for view in expected_views:
        assert f"{view}=100.00%" in out


def test_changed_pixel_mask_excludes_shared_background_and_validates_projection(tmp_path, monkeypatch):
    # Half canvas is render_image.BACKGROUND_RGB in both images; only non-background pixels count in denominator.
    ctrl_arr = np.full((10, 20, 3), render_image.BACKGROUND_RGB, dtype=np.uint8)
    exp_arr = ctrl_arr.copy()
    ctrl_arr[:, :10] = (40, 80, 120)
    exp_arr[:, :10] = (40, 80, 120)
    exp_arr[:, :5] = (140, 80, 120)  # 50% of active pixels, 25% of full canvas
    _, active_pct = ab_maps.changed_pixel_mask(Image.fromarray(ctrl_arr), Image.fromarray(exp_arr))
    assert active_pct == pytest.approx(50.0)

    # All-background pair returns 0.0 without ZeroDivisionError
    bg = Image.new("RGB", (10, 10), render_image.BACKGROUND_RGB)
    _, bg_pct = ab_maps.changed_pixel_mask(bg, bg.copy())
    assert bg_pct == 0.0

    # Invalid projection fails fast before loading saves
    loaded: list[Path] = []
    monkeypatch.setattr(ab_maps, "load_world", lambda p: loaded.append(p))
    with pytest.raises(ValueError, match="Unknown projection"):
        ab_maps.render_ab_maps(tmp_path / "a.bloom", tmp_path / "b.bloom", tmp_path / "out.png", ["plates"], projection="mercator")
    assert loaded == []

    # Globe projection uses square width x width canvas
    seen_dims: list[tuple[int, int]] = []
    monkeypatch.setattr(
        render_image,
        "render_png",
        lambda _w, _proj, _view, w, h: seen_dims.append((w, h)) or (_ for _ in ()).throw(StopIteration()),
    )
    with pytest.raises(StopIteration):
        ab_maps.render_world_view(object(), "plates", "globe", 600)
    assert seen_dims == [(600, 600)]
