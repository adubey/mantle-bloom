# Phase 4 atmospheric CFD retirement

Principle 2 calls for a useful simulation pace. Principle 3 calls for resolving fast
atmospheric processes in aggregate over geologic steps. Once seasonal HEALPix winds drive
currents and moisture, the extra one-day CFD integration adds a second atmospheric state
and a measurable cost to steps formerly using `wind_model=cfd`.

## Paired timing plan

Compare the Phase 3 merge `69a80b3a` with the Phase 4 branch on the same Mac, using the
same pinned Python dependencies and native extension in separate worktrees. Use the G4
6.2 Myr v1 save, seed `443034896`, SHA-256
`43ce1c41e23589eb3be2dc56ce644182bbaa382c7405b5151f5162ca137fb65d`. Force the
legacy `cfd` setting in both arms. Keep saved densities and controls, advance one untimed
0.5 Myr step, then time three consecutive 0.5 Myr steps. Start each arm with no other
replays or tests running. Use the median total step wall time as the primary metric and
compare the range and the baseline's separately timed `_advance_fluid_dynamics` share.

```sh
backend/.venv/bin/python bin/debug/profile_phases.py --load <local-save> \
  --scenarios step --wind-model cfd --step-years 500000 --warmup 1 --steps 3 \
  --json <private-output>
```

Expect the paired median to fall by roughly the baseline atmospheric phase time, up to
a few seconds per step depending on the saved grid. Use a positive median reduction
relative to the observed spread as evidence, and repeat both arms if the reduction is
within the observed spread. Runtime varies with terrain and hydrology work across these
steps. The RFC's density-4 climate-call ceiling is a separate measurement.

## First timing pair

| Arm | Revision | Step seconds | Median | Peak RSS |
| --- | --- | --- | ---: | ---: |
| Phase 3, legacy CFD selected | `69a80b3a` | 48.92, 54.77, 44.08 | 48.92 s | 1.73 GB |
| Phase 4, legacy setting accepted | `30cf737f` | 24.61, 44.70, 35.65 | 35.65 s | 1.61 GB |

The same-host median fell by 13.27 s (27.1%). At each corresponding step the
reduction was 8.43–24.32 s. The baseline profile attributed 2.10 s per step to the
CFD phase including its forcing snapshot, of which 2.00 s was the CFD advance.
Glacier marching averaged 1,220 calls and 38.83 s per step on Phase 3, and 925 calls
and 27.22 s on Phase 4. The annual temperature field changes that downstream work
when continuing a world that used CFD air temperature. The directly traced CFD
phase quantifies the removed work. Whole-step savings vary with the ice trajectory
and world. A second pair uses the same settings with the arm order reversed.

## Repeated timing pair

| Arm | Revision | Step seconds | Median | Peak RSS |
| --- | --- | --- | ---: | ---: |
| Phase 4 | `47b610cc` | 24.38, 44.59, 35.53 | 35.53 s | 1.61 GB |
| Phase 3 | `69a80b3a` | 48.49, 54.07, 42.73 | 48.49 s | 1.64 GB |

The repeat again measured a 27% reduction in median whole-step time. The direct
CFD phase averaged 2.16 s per baseline step. Glacial work took 37.89 s per step
on Phase 3 and 27.07 s on Phase 4. The two pairs ran in opposite arm order on the
same 16 GB Apple Silicon host with no other detected simulation or test runs.
[Raw samples](step-timing.json) record all four arms.

## Save compatibility plan

The three exact G4 fixtures and the owner-approved 132.6 Myr v5 conversion cover
decoders and worlds across 6.2–225.1 Myr. The original 132.6 Myr pickle-envelope
fixture is absent from the current B2 listing. The envelope unit regression
constructs a nonempty `AtmosphereCFDState` and a unitless humidity cache, then
checks migration, both view renders, and a production step. A separate v5
regression puts a nonempty CFD payload into a v5 manifest before loading.
The trusted real fixtures are held privately.

```sh
backend/.venv/bin/python bin/debug/rfc0022_phase4_compat.py <local-save> > <private-output>
```

Each fixture loads, renders non-background wind arrows and temperature pixels, and
advances a 0.5 Myr step. Post-step precipitation must be finite with positive mean.
Record the atmospheric, interface, land-water and ice ledger residuals. Ice closure
uses the G4 throughput denominator, the maximum of closing ice, accumulation,
surface melt and 1 m³.

## Save compatibility results

Phase 4 revisions `b3628f6d` and `b9515e05` loaded, rendered, and stepped all four worlds.
The 132.6 and 225.1 Myr v5 manifests contained nonempty atmospheric CFD state.
Both worlds dropped it at load and advanced without recreating it. The fresh-world
render unit tests also found temperature pixels and wind arrows. The compact
[save results](save-compatibility.json) include input hashes and pixel counts.

| Input age and format | End age (Myr) | Atmosphere | Interface | Land water | Ice |
| --- | ---: | ---: | ---: | ---: | ---: |
| 6.2 Myr, v1 bare pickle | 6.7 | 1.49e-14 | 1.90e-16 | 9.35e-17 | 5.69e-16 |
| 67.4 Myr, v5 | 67.9 | 1.18e-14 | 0.00e+00 | 2.45e-17 | 3.35e-16 |
| 132.6 Myr, v5 conversion | 133.1 | 1.23e-14 | 0.00e+00 | 3.37e-16 | 7.71e-16 |
| 225.1 Myr, v5 | 225.6 | 7.69e-15 | 0.00e+00 | 3.33e-16 | 1.84e-16 |

## Render review checks

The nside 128 grid paints an isolated cell on a 400 × 222 Eckert IV map, including
when its center projects close to integer pixel coordinates. Rendering a saved
snapshot also works with the wind-solver geometry builder disabled. The renderer
shares a base grid cached by nside.

With the 132.6 Myr cached snapshot at density 4, a 1100 × 611 Eckert IV render
rotated by 1.3 rad about (0.4, −0.5, 0.7) took 270 ms on the first wind call.
Warm medians across five calls per view were 154 ms for wind and
166 ms for temperature. This measures PNG rendering on the same Mac
with climate already cached.

## Generation and checks

The complete age-zero `stats_history[0]` dictionaries matched between Phase 3
and Phase 4 for random and cratons-first generation. Both used seed 11, six
plates, and node, climate and legacy fluid densities of 0.5. The fresh-world
regression also checks that random generation solves climate once and records
one age-zero entry.

Ruff, dead-code and duplication checks, the native release build, and 60
frontend tests, lint and build passed. The local backend run covered 597
targeted tests. Two tests used fixtures that depended on the retired solver.
Both affected files passed all 99 tests after updating those fixtures. The
legacy module-path assertion passed separately. GitHub CI runs the broader
affected suite.
