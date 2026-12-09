# 9. Other topics

[Back to the Simulation Model index](../simulation-model.md) · Previous: [Ledgers](ledgers.md)

![Temperature view: annual land air temperature, advected sea-surface temperature over open ocean, and ice-surface temperature over glaciers and sea ice.](../img/user-guide/temperature.png)

*Temperature render (`view=temperature`, Behrmann) of `earth-etopo2022.bloom`. Temperature
drives biomes, ice, and hydrology, but it is a field produced by the layers in the earlier
pages rather than a layer of its own — which is why it lives here.*

## What did not fit the eight layers

The first eight pages follow water and rock through the planet. Everything else the model
does — making the picture, classifying the surface, tuning the knobs, and the reference
detail behind each page — is gathered here so nothing from the original docs is lost.

### Making the picture

Projections (`projections.py`, Behrmann and Eckert IV among them), the PNG renderer
(`render_image.py`, with parallel Rust rendering), view rotation shared by every map, the
tessellated WebGL views that draw the plate node mesh in the browser, and the four inspectors
(Plate, River, Lake, Plates & Faults) that draw raw JSON client-side. Ice smoothing on the
maps also lives here. See [Rendering and inspectors](rendering-and-inspectors.md) and
[Debug map views](../debugging/map-views.md) for the diagnostic views (`geomorph`,
`elevReason`, `overlapAge`, `nodeAge`, `speckle`, and friends).

### Biomes, resources, and soil

Biome classification (`biomes.py`) reads the climate fields and paints the combined view.
Resources and soil quality (`geology.py`, plus volcanism's own eruption roll) get their own
map views (`resources`, `soilQuality`). Live tuning knobs
(`world.TUNING_MULTIPLIER_FIELDS`) scale process rates without restarting the world; their
effect sizes are tabulated in the reference. See [Climate: biomes](climate.md#biomes-biomespy)
and [Surface processes: resources and soil](surface-processes.md#resources-and-soil-geologypy-plus-volcanismpys-own-eruption-roll).

### Generation extras

Painted worlds, outline sketches, and the synthetic relief that gives a newborn world a
tectonic past live with plate generation in [Foundations and generation](foundations.md).
The mountain-range model has its own page: [Mountain-range view](../mountain-range.md).

### Around the model

- [Architecture](../architecture.md) — stack, request flow, module map.
- [API reference](../api-reference.md) — every route the frontend uses, including
  `/worlds/{world_id}/render`, `/plates`, `/rivers`, `/lakes`, and `/range/api`.
- [Save compatibility](../save-compatibility.md) — what may change in pickled state.
- [Design principles](../design-principles.md) and [Related work](../related-work.md).
- [Debugging](../debugging.md) — offline CLI, replay logs, and the per-topic script guides.
- [Profiling](../profiling.md), [Hosting](../hosting.md), [Packaging](../packaging.md),
  [Release notes](../release-notes.md), [Hex export format](../hex-export-format.md).

### Detailed reference (the original topic pages)

These six pages keep the full rules, units, constants, and code locations behind the eight
layer pages, with their original anchors intact:

- [Foundations and generation](foundations.md)
- [Tectonics and lithosphere](tectonics.md)
- [Climate and atmospheric flow](climate.md)
- [Surface processes and resources](surface-processes.md)
- [Hydrology and glaciation](hydrology.md)
- [Rendering and inspectors](rendering-and-inspectors.md)
