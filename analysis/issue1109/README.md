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
Record the atmospheric, interface, land-water and ice ledger residuals.
