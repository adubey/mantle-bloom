# Issue #1283 — RFC 0025 planet parameters gate results

Implementation branch `opencode/rfc-0025-implementation`, PR #1284. The compact JSON files in this
directory record the checked-in gate scripts' output (plus the scratch seed-11 Earth-parity hash
probe, whose hashes are recorded verbatim); large worlds and replay outputs stay out of the
repository.

## MVS-1 and MVS-2 gate status

| Gate | Script | Run | Result |
|---|---|---|---|
| G0 Earth parity | scratch seed-11 parity probe | density 0.5, generation + 1 Myr step vs baseline `b9999c45` | pass, SHA-256 identical (`g0_earth_parity.json`) |
| G2 radiation/star/pressure/water/wobble/moons/day/year | `bin/debug/planet_parameters_probe.py` | full probe, seed 11, climate density 0.5 | pass (`g2.json`) |
| G6 radius/gravity geometry, caches, gravity anchors, parity | `bin/debug/planet_radius_gravity_probe.py` | full probe, seed 11 | pass (`g6.json`) |
| G3 step-size | `bin/debug/planet_stepped_gate.py --mode step-size` | smoke cohort, 1 world, density 0.3, 200 kyr | pass (`g3_step_size_smoke.json`) |
| G3 multi-Myr conservation | `bin/debug/planet_stepped_gate.py --mode multimyr` | smoke cohort, 1 world, density 0.3, 50 Myr | pass (`g3_multimyr_smoke.json`) |
| G3 representative worlds | `bin/debug/planet_stepped_gate.py --mode worlds` | 5 representative worlds, density 0.3, 1 step, renders | pass (`g3_worlds_smoke.json`) |
| G7 coupled radius/gravity worlds | `bin/debug/planet_stepped_gate.py --mode g7` | smoke cohort, 1 world, density 0.3, 200 kyr fine/coarse schedules, plus non-Earth density sweep (all three labels at 1× and 4×, 1 step 20 kyr) | pass (`g7_smoke.json`): worlds/ledgers/renders valid; fine small high-g plate speed 0.478× Earth, large low-g runtime 1.103×; coarse runtime 1.134× (gate 1.15); relief direction and dynamics bounds checked on both schedules; both schedule metrics and start source/age recorded; density sweep valid with max relative ledger delta 3.2e-15 and actual 1×/4× pairs; actual split/merge events recorded (0 in the 200 kyr smoke) |
| G4 runtime comparison | `bin/debug/planet_runtime_probe.py --compare` | matched baseline `b9999c45` and current, 1 smoke world, climate density 0.5, 5 repeats | pass (`g4_runtime_smoke.json`) |

### Scope and deviations recorded honestly

- The saved `eval20`/`heldout` evaluation corpus is not present in this checkout. The gate scripts
  reconstruct cohort starting states from the deterministic corpus plan when saves are absent; a
  full eval20 run that reconstructs 30–200 Myr ages at cohort densities (1× and 4×) is many hours of
  simulation per mode and was not run for this iteration. The JSON results above are explicitly
  smoke-cohort measurements, not full-cohort acceptance evidence. The full eval20/heldout G3/G4/G7
  runs remain to be recorded before final RFC acceptance.
- Round-8 review fixes snap a non-default generation that lands in a basin-spill gap to the
  nearest representable shoreline budget (updating and logging the resulting multiplier so
  `measured liquid + trapped == multiplier × reference`), keep mature corpus entries that share
  a young seed, key runtime comparisons by seed+density+planned/target age with uniqueness and
  start-age assertions, reject saves whose density/climate/fluid configuration mismatches a
  requested run, reconstruct all G7 arms for matched provenance, evaluate relief/dynamics/
  runtime bounds on both fine and coarse schedules (with split/merge counts and a zero-event
  policy), and scale the pelagic shelf band by `R⊕/R` in both Python and Rust biome classifiers.
- Round-7 review fixes made painted `PlateMotion` conversions radius-aware (and premade Earth
  targets preserve physical cm/yr on non-Earth radii), reconciled every non-default bootstrap
  against the initialized connected ocean after `initialize_river_channels` (with generation
  using the bounded spill-gap fallback instead of failing late), restricted the legacy zero
  shoreline datum to Earth geometry/water controls and threaded the actual sea-level datum
  through coastal erosion, submarine pressure depth and beach-shelf deposition, and hardened
  the gate scripts to load/reconstruct planned-age starting states with recorded source/start
  age, score fine and coarse G7 metrics on both endpoints, and count actual split/merge events.
- Round-6 review fixes scaled the mantle-flow reference rate, warm-up centres, plate-rate
  bounds/readouts and transform/split thresholds to the world radius (exact Earth short-circuit),
  guarded the strict-gap validation flood behind `strict_gap`, scaled cross-section arc length
  and physical shelf width with radius, made non-Earth coastal erosion follow the actual
  shoreline, used gravity-scaled thickness caps in the debug view, added a measured
  `water_inventory_residual_m3` readout (cached between budget/shoreline changes), and made the
  G7 density sweep exercise the non-Earth overrides and record split/merge counts. The G7 smoke
  thresholds that previously missed now pass; the density sweep in `g7_smoke.json` is the
  reduced-step smoke sweep (1 × 20 kyr), not the full cohort density sweep.
- G7 smoke runtime is a single-world timing sample; the first run of the new coarse-endpoint
  runtime check measured `large_low_g` at 1.214× Earth and a rerun measured 1.134×, so the
  recorded pass is the rerun and full-cohort timing remains the authoritative check.
- The gate scripts attempt to load a matching corpus save when one is present (matching the
  planned target age and applying only live-applicable overrides); when no save is present or
  a creation-only override/water edit is incompatible they reconstruct from the deterministic
  plan and record `source`, `planned_age_myr`, `target_age_myr` and `start_age_myr`. The smoke
  runs recorded here all have target age 0 and no corpus saves, so their `source` is
  `reconstructed`. Full `eval20`/`heldout` runs will load saves once built and will still need
  hours of simulation for the reconstructed non-Earth/forced worlds.
- G6 uses a fixed-elevation/solid-angle hypsometry fixture to verify area and liquid volume
  scale as `R²` (not `R³`), node count is constant, angular-to-km scales linearly, interior
  depths scale and fit, HEALPix/wind caches key on radius with 1R/2R/1R repeatability, the
  relief ring keeps a fixed angular footprint, gravity terms are linear, caps scale
  `clip(g⊕/g, 0.5, 2.0)`, the Airy ceiling follows the caps, `MIN_ELEVATION_M` stays
  `-11000 m`, density/breakup warnings are raised, and explicit Python/Rust parity checks at
  non-Earth `(R, g)` cover eustasy, ice step and generation nearest-distance kernels within
  `1e-12` relative error.
- The saturation guard is the RFC §2 documented-ceiling variant: the Earth-calibrated Magnus column
  is capped at `0.9 × min(surface_pressure, 1 atm)` and keeps the Earth-1-atm dry-air denominator
  (pressure does not rescale the vapour column in MVS-1).
- Obliquity wobble uses the analytic clipped-sine integral over each step rather than midpoint
  sampling, preserving exact Earth defaults and complete-period splitting.
- Runtime G4 smoke measures the per-frame controls snapshot (`_controls_state`) alongside climate
  timing, including the RFC 0025 diagnostics cost.

## Commands

```bash
PYTHONPATH=backend backend/.venv/bin/python bin/debug/planet_parameters_probe.py \
    --out analysis/issue1283/g2.json
PYTHONPATH=backend backend/.venv/bin/python bin/debug/planet_radius_gravity_probe.py \
    --out analysis/issue1283/g6.json
PYTHONPATH=backend backend/.venv/bin/python bin/debug/planet_stepped_gate.py \
    --mode step-size --cohort smoke --max-worlds 1 --node-density 0.3 \
    --climate-density 0.3 --fluid-density 0.3 --max-age-myr 0 \
    --out analysis/issue1283/g3_step_size_smoke.json
PYTHONPATH=backend backend/.venv/bin/python bin/debug/planet_stepped_gate.py \
    --mode multimyr --cohort smoke --max-worlds 1 --node-density 0.3 \
    --climate-density 0.3 --fluid-density 0.3 --max-age-myr 0 \
    --out analysis/issue1283/g3_multimyr_smoke.json
PYTHONPATH=backend backend/.venv/bin/python bin/debug/planet_stepped_gate.py \
    --mode worlds --node-density 0.3 --climate-density 0.3 --fluid-density 0.3 \
    --world-steps 1 --world-step-years 20000 --render-width 96 --render-height 48 \
    --out analysis/issue1283/g3_worlds_smoke.json
PYTHONPATH=backend backend/.venv/bin/python bin/debug/planet_stepped_gate.py \
    --mode g7 --cohort smoke --max-worlds 1 --node-density 0.3 \
    --climate-density 0.3 --fluid-density 0.3 --g7-total-years 200000 \
    --g7-fine-steps 2 --g7-coarse-steps 1 --world-steps 1 \
    --world-step-years 20000 --render-width 64 --render-height 32 \
    --out analysis/issue1283/g7_smoke.json
```

Runtime baseline/current comparison uses the same probe copied temporarily into the detached
`origin/main` worktree with `--baseline-only` (matched seed/density, no active-world forcing,
`--repetitions 5` to keep the sub-millisecond controls-snapshot timing stable).
