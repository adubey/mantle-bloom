# Simulation Model

This guide explains how Mantle-Bloom builds and changes a planet. It is organised as a walk
down through the planet's layers. Each page starts with a picture from a real run and
explains what you are seeing, then gives the rules, units, and code locations behind it.

The simulation represents terrain as cells attached to moving plates. Climate, water, ice,
and erosion act on that terrain; map views turn the model state into pictures.

![A conceptual planet with callouts for moving plates, mountain building, climate, surface water, and the mantle.](img/issue-514/simulation-model-overview-annotated.svg)

*Conceptual overview of the systems described in these pages. The arrows identify features
in the illustration; it is an educational image, not a rendered Mantle-Bloom world. The
layer pages below lead with renders from a real world instead.*

For how this model compares with climate models, plate reconstruction tools and geodynamics
codes, see [Related work](related-work.md).

## The planet, layer by layer

| # | Page | Start here for |
|---|---|---|
| 1 | [Plates](simulation-model/plates.md) | What a plate is, how plates move, collide, split and merge, and how to read the Plate Inspector |
| 2 | [Glaciers](simulation-model/glaciers.md) | The glacier march in `/range` as temperature falls, and how ice erodes and deposits |
| 3 | [Lakes and rivers](simulation-model/lakes-and-rivers.md) | Drainage at low elevation, the lake tree, stream-power erosion, and sediment deposition |
| 4 | [Wind and rain](simulation-model/wind-and-rain.md) | Seasonal wind, evaporation, rain shadows, and moisture recycling |
| 5 | [Oceans](simulation-model/oceans.md) | Currents and gyres, heat transport, what counts as ocean, bathymetry and sea level |
| 6 | [Lithosphere](simulation-model/lithosphere.md) | Hc and Hm, Hm max, isostasy, mantle plumes, cratons, faults and volcanism |
| 7 | [Interfaces between layers](simulation-model/interfaces.md) | Every hand-off between plates, climate, water, ice, rock, saves and maps |
| 8 | [Ledgers](simulation-model/ledgers.md) | The rock, water, ice, craton, slab and atmosphere accounts, and how to read a residual |
| 9 | [Other topics](simulation-model/other.md) | Rendering, biomes, resources, tuning, generation extras, and the detailed reference pages |

Screenshots are documented in [img/user-guide/README.md](img/user-guide/README.md), with the
capture script in `bin/debug/capture_user_guide_images.py`. When model behaviour changes,
update the matching layer page so readers and developers keep the same description of the
current model.

## Detailed reference and implementation map

The six reference pages keep the full rules and the code map. Their anchors are unchanged, so
existing links from RFCs, issues, and the debugging guides keep working.

| Reference page | Main implementation areas |
|---|---|
| [Foundations and generation](simulation-model/foundations.md) | `geometry.py`, `plates.py` generation, `continent_layout.py`, `plate_partition.py`, `layout_lattice.py`, `synthetic_relief.py`, `painted_world.py`, `worldsketch.py`, `mantle.py` |
| [Tectonics and lithosphere](simulation-model/tectonics.md) | `plates.py`, `quad_tectonics.py`, `lithosphere_plate.py`, `rheology.py`, `orogeny.py`, `merge_split.py`, `gaps.py`, `cratons.py`, `faults.py`, `volcanism.py`, `plumes.py`, `terranes.py` |
| [Climate and atmospheric flow](simulation-model/climate.md) | `hydroclimate/climate.py`, `climate_wind.py`, `climate_moisture.py`, `biomes.py` |
| [Surface processes and resources](simulation-model/surface-processes.md) | `hydroclimate/erosion.py`, `bathymetry.py`, `eustasy.py`, `geology.py`, `lithosphere.py` |
| [Hydrology and glaciation](simulation-model/hydrology.md) | `hydroclimate/hydrology.py`, `lakes.py`, `ice_sheet.py`, `coastline.py` |
| [Rendering and inspectors](simulation-model/rendering-and-inspectors.md) | `projections.py`, `render_image.py`, backend routes in `main.py`, frontend map and inspector components |

## Detailed section links

- [Why not a grid](simulation-model/foundations.md#why-not-a-grid)
- [Plate-local frames](simulation-model/foundations.md#plate-local-frames)
- [Initial plate generation (plates.py)](simulation-model/foundations.md#initial-plate-generation-platespy)
- [Cratons-first layout (continent_layout.py, plate_partition.py)](simulation-model/foundations.md#cratons-first-layout-continent_layoutpy-plate_partitionpy)
- [Painted worlds (painted_world.py)](simulation-model/foundations.md#painted-worlds-painted_worldpy)
- [Outline sketches (worldsketch.py)](simulation-model/foundations.md#outline-sketches-worldsketchpy)
- [Mantle flow (mantle.py)](simulation-model/foundations.md#mantle-flow-mantlepy)
- [Plate motion and deformation (torque.py's coupled solve and Plate.deform)](simulation-model/tectonics.md#boundary-evolution)
- [Quad-surface deformation (quad_tectonics.py)](simulation-model/tectonics.md#quad-deformation)
- [Orogenic relief before delamination (orogeny.py)](simulation-model/tectonics.md#orogenic-relief)
- [Merge and split (merge_split.py)](simulation-model/tectonics.md#merge-and-split)
- [Splitting along rift lines (rift_damage.py, rift_lines.py, rift_strength.py)](simulation-model/tectonics.md#splitting-along-rift-lines)
- [Whole-sphere coverage: local thinning-then-melting, plus a whole-sphere fallback (gaps.py)](simulation-model/tectonics.md#gap-filling)
- [Per-node crust type](simulation-model/tectonics.md#per-node-crust-type)
- [Cratons (cratons.py)](simulation-model/tectonics.md#cratons)
- [Mantle plumes (plumes.py, terranes.py)](simulation-model/tectonics.md#mantle-plumes)
- [Volcanism (volcanism.py, plus lithosphere_plate.deform_columns)](simulation-model/tectonics.md#volcanism)
- [Faults (intraplate) (faults.py)](simulation-model/tectonics.md#faults)
- [Projections (projections.py)](simulation-model/rendering-and-inspectors.md#projections-projectionspy)
- [Render image (render_image.py)](simulation-model/rendering-and-inspectors.md#render-image-render_imagepy)
- [Rotating the view](simulation-model/rendering-and-inspectors.md#rotating-the-view)
- [Plate Inspector](simulation-model/rendering-and-inspectors.md#plate-inspector)
- [Climate (climate.py)](simulation-model/climate.md#climate-climatepy)
- [Biomes (biomes.py)](simulation-model/climate.md#biomes-biomespy)
- [Surface-wind contract](simulation-model/climate.md#surface-wind-contract)
- [Climate rendering](simulation-model/climate.md#rendering)
- [Legacy atmosphere settings](simulation-model/climate.md#legacy-atmosphere-settings)
- [Erosion (erosion.py)](simulation-model/surface-processes.md#erosion-erosionpy)
- [Bathymetry (bathymetry.py)](simulation-model/surface-processes.md#bathymetry-bathymetrypy)
- [Eustatic sea level (eustasy.py)](simulation-model/surface-processes.md#eustatic-sea-level-eustasypy)
- [Live tuning knobs (world.TUNING_MULTIPLIER_FIELDS)](simulation-model/surface-processes.md#live-tuning-knobs-worldtuning_multiplier_fields)
- [Resources and soil (geology.py, plus volcanism.py's own eruption roll)](simulation-model/surface-processes.md#resources-and-soil-geologypy-plus-volcanismpys-own-eruption-roll)
- [Hydrology: rivers and lakes (hydrology.py)](simulation-model/hydrology.md#hydrology-rivers-and-lakes-hydrologypy)
- [Lakes are an explicit object tree (lakes.py, not hydrology.py)](simulation-model/hydrology.md#lakes-are-an-explicit-tree)
- [Lake vs. sea tiers: numerical depth guards by size](simulation-model/hydrology.md#lake-vs-sea-tiers-numerical-depth-guards-by-size)
- [Glaciation (hydrology.py)](simulation-model/hydrology.md#glaciation-hydrologypy)
- [River Inspector](simulation-model/hydrology.md#river-inspector)
- [Lake Inspector](simulation-model/hydrology.md#lake-inspector)
- [Plates & Faults view](simulation-model/rendering-and-inspectors.md#fault-inspector)
- [Coastline (coastline.py)](simulation-model/hydrology.md#coastline-coastlinepy)
- [Known simplifications](simulation-model/foundations.md#known-simplifications)
