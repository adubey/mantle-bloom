# User-guide screenshots

Real renders for the [simulation-model guide](../../simulation-model.md), captured by
`bin/debug/capture_user_guide_images.py`. World maps are `render_image.render_png`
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

Re-run the script to refresh every image after a rendering change. The Plate Inspector,
River Inspector, and Lake Inspector are client-rendered JSON views with no PNG route, so
their data is shown here through the matching render views; capture browser screenshots of
those three separately if pixel-true UI shots are ever needed.
