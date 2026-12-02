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
