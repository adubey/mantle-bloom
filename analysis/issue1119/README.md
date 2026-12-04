# Ocean wind terrain (#1119)

Principle 8 requires atmospheric flow to react to the air-facing surface. With a
fixed ocean mask, land terrain and sea level, changing seafloor depths must
leave the annual and seasonal winds identical.

## Comparison plan

Use a single start save generated on detached `origin/main` for registered
tuning seed 910211954, with node density 1, climate density 4, fluid density
0.5 and otherwise default generation. Compare fresh production climate solves
at 0 Myr from identical bytes, with zero lagged recycling. Both arms use the
same Python and pinned dependencies, native kernels, climate density and thread
settings. The arm changes only the wind treatment of ocean elevations. Allow
currents and SST to respond to the new winds. No tectonic steps are involved.

Primary measures are area-weighted annual rain over all land, over land within
500 km of the coast and over ocean, and net atmospheric water import onto land.
Expect a coastal increase of order 0–30 mm/year, a smaller change averaged
across all land and an uncertain ocean sign. A rise of at least 50 mm/year
over all land would warrant testing whether this closes a substantial part of
the G4 land deficit. Smaller changes are screening evidence for this snapshot.
Expect local coastal wind-vector changes of a few m/s and an ocean mean speed
change below 1%. For deterministic reruns the rainfall allowance is
0.01 mm/year. The atmospheric ledger must close below 1e-10 and the interface
and parent transfers below 1e-12. The wind-invariance unit regression is the fix
criterion. A single snapshot cannot establish the effect across world ages
or continent layouts.

## Result

Using sea-surface height for the wind terrain increased coastal rainfall by
24.59 mm/year and net atmospheric water import onto land by 9.94 mm/year.
Mean rain across all land increased by 9.27 mm/year (1.8%), with a 0.04 mm/year
increase in the deep interior. The all-land increase fell below the
50 mm/year screening threshold for a substantial contribution to
[#1107](https://github.com/adubey/mantle-bloom/issues/1107).

| Metric | Control at `78ab31a4` | Experiment at `5f3fa45f` | Δ | Variability / noise | Gate / target | Status |
| --- | ---: | ---: | ---: | ---: | --- | --- |
| Coastal land rain (mm/year, within 500 km) | 1183.836 | 1208.428 | +24.592 | 0.01 assumed | 0 to +30 expected | PASS |
| All land rain (mm/year) | 513.810 | 523.080 | +9.270 | 0.01 assumed | Positive response | PASS |
| Deep interior rain (mm/year, beyond 1,500 km) | 8.858 | 8.894 | +0.036 | 0.01 assumed | Diagnostic | — |
| Polar land rain (mm/year, at or above 60° absolute latitude) | 90.575 | 93.101 | +2.526 | 0.01 assumed | Diagnostic | — |
| Ocean rain (mm/year) | 2713.316 | 2712.756 | −0.559 | 0.01 assumed | Diagnostic | — |
| Global rain (mm/year) | 2011.922 | 2014.497 | +2.575 | 0.01 assumed | Diagnostic | — |
| Net atmospheric water import per land area (mm/year) | 358.829 | 368.773 | +9.944 | 0.01 assumed | Diagnostic | — |
| Mean annual ocean wind speed (m/s) | 4.703 | 4.717 | +0.014 | — | <1% change | PASS |
| Maximum seasonal atmospheric residual | 7.90e−15 | 1.68e−14 | +8.87e−15 | — | <1e−10 | PASS |
| Parent rainfall transfer residual | 2.54e−16 | 1.91e−16 | −6.25e−17 | — | <1e−12 | PASS |
| Interface rainfall transfer residual | 2.13e−16 | 2.12e−16 | −2.72e−19 | — | <1e−12 | PASS |

The largest annual horizontal wind-vector difference was 4.10 m/s on coastal
land and 4.96 m/s over ocean on the latitude–longitude interface. The paired
maps show changes concentrated in coastal and ocean patches. The wind map
includes redrawn streamlines. The regional rain means use interface cell areas.
Net import is native-grid effective rain minus land evaporation in the seasonal
steady-state water budget. The two grids classify coasts at different resolutions.

Changing synthetic seafloor depths while holding land, ocean mask and sea level
fixed changed the eastward wind by up to 2.67 m/s before the fix. The regression
requires exact equality of each season's two vector components and effective
wind speed after the fix. The prior Phase 2 diagnostic now compares moisture
using captured historical wind forcing so it can still check moisture parity.

## Reproduce

Generate the shared start save once from the detached baseline with
`generate_world(910211954, node_density=1.0, climate_density=4.0, fluid_density=0.5)`.
Set `world.climate_cache = None` and write `persistence.save_exact_bytes(world)`.
The local input was `start.bloom` with SHA-256
`9050b085626af7e3314376fc72e1134c6aca6b7f7aa483ec9c723e500a2a27d3`.
The save is reproducible from the seed and is stored locally with the raw captures.

Run from each arm's worktree, pointing to the same snapshot script on the issue
branch and the same input bytes.

```bash
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONPATH=backend /usr/bin/time -l \
  backend/.venv/bin/python <issue-worktree>/bin/debug/rfc0022_ocean_wind_snapshot.py \
  <start-save> <arm-output>
```

The control and experiment finished in 5.24 s and 5.26 s wall time, including
load, one solve and writing the output. Peak RSS was 772 MB and 717 MB,
respectively. These snapshot timings describe the runs. They carry no
performance acceptance threshold. The compute budget reported no other
heavy runs before either arm started. The [compact results](snapshot.json)
contain the full metric precision for the two completed arms.
