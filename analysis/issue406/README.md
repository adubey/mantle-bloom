# RFC 0006 gate: can an all-ocean world make a continent today? (#406)

Diagnosis for [RFC 0006](../../rfc/0006-intra-oceanic-arcs.md)'s source-attribution gate.
No model code changed. Full series: [stripped.json](stripped.json).

## Result

On seeds 7, 11 and 2024, over 500 Myr, a world that starts all-ocean:

- never gains a continental-coded cell or a continental plate;
- never uses the elevation-driven reset. All 439,061 melting nodes, in 43,986
  `_erupt_melted_nodes` calls, were at least 3.8 km below the 0 m datum, so the reset route
  booked 0 m³ through both the column pass and `_open_rift`;
- does gain continental *material*, all from one path: conversion of docked plume plateau
  (`quad_tectonics._convert_buoyant_on_continental`, booked as `juvenile_plateau_m3`).

| Seed | Booked from plume plateau, 0–500 Myr (M km³) | Mean rate (km³/yr) | Deeply subducted (M km³) | Live at 500 Myr (M km³) | Most area above 0 m at any checkpoint |
|---|---|---|---|---|---|
| 7 | 360.9 | 0.72 | 316.9 | 40.3 | 0.14% |
| 11 | 165.5 | 0.33 | 161.6 | 2.3 | 0.03% |
| 2024 | 208.7 | 0.42 | 205.6 | 0.3 | 0.01% |

The live material sits on oceanic-coded columns. Conversion applies to any cell that
receives the buoyant crust, whatever its crust code (#622), and does not recode it. The
rest of the losses (rift thinning, collision subduction) are in the JSON.

So the existing routes do not rebuild continent from an all-ocean start. They do create
some continental material, so a later oceanic-arc test must report plume-plateau
conversion separately from arc maturation.

## What "stripped" means here

`strip_continents` in
[attribute_reset_sources.py](../../bin/debug/attribute_reset_sources.py) runs on the plates
as soon as generation builds them, before the mantle fit, rock ages, water budget and
ledgers:

- every plate and cell is oceanic;
- every column is replaced by the oceanic reference column plus generation's ocean-floor
  noise amplitude;
- continental material, cratons and belt marks are zero;
- synthetic relief is off, since it draws belts from the continental layout.

Plate layout and seed are the default world's. Because the water budget is taken from the
stripped basins at sea level 0 m, it is not the default world's water volume.

## Reproduce

```sh
backend/.venv/bin/python bin/debug/attribute_reset_sources.py --strip \
  --out analysis/issue406/stripped.json --save-dir /tmp/mantle-bloom-issue406
```

Model at `797411b8` (the JSON records `3ebb6811`, which adds only the script change),
density 1, 5 Myr steps, 100 Myr checkpoints, no control overrides, Python 3.14.11. The
three seeds took 24 minutes in series, with a peak RSS of 1.0 GB. Final saves are not kept.

## The earlier #407 runs were not stripped

[#407's runs](../issue407/README.md) were described as a "stripped baseline" and used to
answer this question too, but they were default worlds: seeds 7, 11 and 2024 started with
260, 162 and 123 M km² of continental area. Their zero-recode result holds for default
worlds only.

## What this does not establish

- Nothing beyond 500 Myr, other densities or other step sizes.
- The reset rule tests elevation against 0 m, not against sea level, which fell to about
  −110 m in these runs. No melting node came near either.
- Nothing about oceanic arcs, which are not implemented.
