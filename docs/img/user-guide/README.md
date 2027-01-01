# User-guide screenshots

Real renders for the [simulation-model guide](../../simulation-model.md), captured by
`bin/debug/capture_user_guide_images.py`. Except for [settled ETOPO Earth v2](#settled-etopo-earth-v2), world maps are `render_image.render_png`
(Behrmann, 1400 × 770) of `~/Documents/Mantle-Bloom Saves/earth-etopo2022.bloom`
(66 plates, elapsed 0 years, no stepping). Range frames are hillshaded renders of the
`/range` frame arrays (seed 1, 2 km grid), not browser screenshots.

| File | Source |
|---|---|
| `plates.png` | `view=plates` — same data as the Plate Inspector |
| `lakes-rivers-world.png`, `combined.png`, `temperature.png` | `view=elevation` / `combined` / `temperature` |
| `rain.png`, `wind.png` | `view=precipitation` / `wind` |
| `ocean-currents.png` | `view=oceanCurrents` |
| `lithosphere-hc.png`, `lithosphere-hm.png`, `plumes.png`, `craton.png`, `geomorph.png` | `view=hc` / `hm` / `plumes` / `craton` / `geomorph` |
| `dropdown-plate-inspector.png`, `dropdown-debug-inspectors.png` | Real open-menu screen captures (desktop Chrome, local admin session, `?deb`, seed 42 world), cropped to the menu |
| `plate-inspector-ui.png` | Real app screenshot (headless Chrome via Playwright, local admin session, `?deb`, seed 42 world): Map View reads Plate Inspector, inspector open |
| `quad-tile-split.png` | Diagram drawn by Codex via `bin/swarm.py` from the model's quad-cell geometry (schematic, not a render) |
| `elevation-points.png`, `elevation-points-zoom.png`, `biome.png` | `view=platesDetail` / `biome` |
| `lithosphere-side.png` | Mantle cross-section slice (20°, position 400, boundaries and plumes shown) |
| `glacier-warm/cool/cold.png`, `glacier-march.gif` | `MountainRange` at +2 / −3 / −8 °C, 60 × 20,000 yr; ice 9,332 → 19,480 → 37,424 km² |
| `range-rivers-lakes.png` | `MountainRange` at +4 °C, 2 m/yr rain, 80 × 20,000 yr; max discharge ≈ 26,533 m³/s |

Re-run the script to refresh the standard images after a rendering change. The Plate Inspector,
River Inspector, and Lake Inspector are client-rendered JSON views with no PNG route, so
their data is shown here through the matching render views; capture browser screenshots of
those three separately if pixel-true UI shots are ever needed.

## Settled ETOPO Earth v2

[biome-etopo-v2-settled.png](biome-etopo-v2-settled.png) shows the [Köppen experiment](../../simulation-model/biomes-resources-soil.md#how-closely-does-the-model-match-earths-climate)
on revision `bb74b352`. The Biome view uses the saved climate at the end of 3,200 water years
(Behrmann, 1400 × 770, seed 1, node and climate density 4). The geological clock stays at
year zero. The scorer recomputes climate on this terrain and reads class IDs directly.
It groups dry-summer tropical savanna (As) with dry-winter savanna (Aw) to match the
reference legend. The [measurement record](../../data/etopo-v2-koppen.json) includes both save checksums.

Use the 1991–2020 files from [Beck et al. (2023)](https://doi.org/10.6084/m9.figshare.21789074.v2).
From the repository root, set `SAVES` to the save directory, `REF` to the folder containing
the two extracted files and `OUT` to an empty output directory. The conversion uses
a Python environment with NumPy and h5py.

```sh
backend/.venv/bin/python bin/debug/settle_water_world.py \
  --save "$SAVES/earth-etopo-v2.bloom" --out "$OUT/settled.bloom" --history "$OUT/history.json"
python3 -I bin/debug/koppen_score.py convert \
  --nc "$REF/ensemble_mean_1p0.nc" --out "$OUT/beck_annual.npz"
backend/.venv/bin/python bin/debug/koppen_score.py score --save "$OUT/settled.bloom" \
  --koppen "$REF/koppen_geiger_0p1.tif" --observed "$OUT/beck_annual.npz" --out "$OUT/score.json"
```

To regenerate just this map, use the same renderer and settings as
[capture_user_guide_images.py](../../../bin/debug/capture_user_guide_images.py).
Keep the standard year-zero `biome.png` separate.

```sh
PYTHONPATH=backend backend/.venv/bin/python - "$OUT/settled.bloom" <<'PY'
from pathlib import Path
import sys
from app import persistence, render_image

world = persistence.load_world_bytes(Path(sys.argv[1]).read_bytes())
image = render_image.render_png(world, "behrmann", "biome", 1400, 770)
Path("docs/img/user-guide/biome-etopo-v2-settled.png").write_bytes(image)
PY
```
