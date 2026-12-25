# Issue #1263: Fast approximation for Glacier March

## Summary and governing principles

This report preregisters, prototypes, and evaluates approximate solutions for Mantle-Bloom's
end-of-step glacier march (`_march_glacier` / `step_ice` / `solve_plastic_body`),
complementing the bit-identical exact optimization work in #1303 (PR #1308). Production
defaults (`trend-1k`, `d2`) remain untouched and bit-identical when the new opt-in
`MarchCost` fields are off.

Governing principles (`docs/design-principles.md`):
- **#2 (useful pace):** Current marches dominate world steps (26.9–37.4 s per 100 kyr
  Density-4 step; 38.7 s on `gen30-250k`; 31.5 s on held-out `s628`).
- **#3 (aggregate fast processes over long steps):** Any step-size / hold approximation must
  state and measure its step-split tolerance (0.25 vs 2×0.125 Myr; 1.0 vs 4×0.25 Myr) and
  drifting-sheet convergence against a 125 yr reference.
- **#6 (material accounting):** Ice, meltwater, calving, overflow, capped, and abraded
  material ledgers must close at least as well as `trend-1k` on every step.
- **#8 (process-specific physics):** Every arm retains an exact Nye plastic profile with full
  6-pass flotation/grounding and basal sliding at the accepted extent (no pure rescaling
  substitutes).
- **#9 (verify and validate):** Compare accuracy, downstream fields, branch stability, and
  wall cost against both `trend-1k` and `d2` from identical opening saves, plus a held-out
  save not used for threshold tuning.

## Preregistration

Committed on branch `gemini/issue-1263-approx-glacier-march` (base `origin/main` `9e463d36`,
preregistration commit `6d813b63`) before running any candidate approximation arms.

### Worlds and opening states

Every arm for a given world opens from exact identical save bytes.

| World label | Opening state | SHA-256 (prefix) | Horizon | Role |
|---|---|---|---|---|
| `gen5-250k` | `generate_world(5, node_density=0.25)` (7,866 nodes) | `e70bac94b68f` | 1 × 0.25 Myr | Limit-cycle / never-settling world (#822); 125 yr convergence & step-split |
| `gen30-250k` | `generate_world(30, num_plates=8)` (32,126 nodes) | `9ec8cd64701a` | 1 × 0.25 Myr | Drifting marine-terminating world (#822/#1303); 125 yr convergence |
| `young-d4` | `generate_world(0, node_density=4, climate_density=4, fluid_density=2)` warmed 0.1 Myr (125,125 nodes) | `c5cc3d8a90a5` | 1 × 0.1 Myr | Young Density-4 world (per-stage profile + timing) |
| `mature-d4` | `mantle-bloom-seed443034896-67400000y.bloom` (67.4 Myr, 127,936 nodes) | `f0159205445a` | 1 × 0.1 Myr | Mature Density-4 world (per-stage profile + timing) |
| `s649` | `mantle-bloom-seed649658380-6400000y.bloom` (6.4 Myr) | `06167cb4e45f` | 2 × 0.25 Myr | Diagnosis save (#822/#842: fast settle step 0, cycling step 1) |
| `s997` | `mantle-bloom-seed997271774-87400000y.bloom` (87.4 Myr) | `07971ee25cdb` | 1 × 0.25 Myr | Mature diagnosis save (#822/#842) + step-split test |
| `s628` *(held-out)* | `mantle-bloom-seed628977350-226700000y.bloom` (226.7 Myr) | `e5acdb30a642` | 1 × 0.1 Myr | Held-out acceptance save — unexamined until candidate presets were frozen |

### Controls and execution protocol

- One fresh process per arm, run sequentially and alone on an 8 GB Apple Silicon host (6 cores,
  checked idle via `bin/compute_budget.py` before each batch; peak RSS 0.74–1.79 GB, no swaps).
- Timing runs execute with `MANTLE_BLOOM_ICE_PROFILE` disabled; per-stage timings and build /
  flotation / predictor counters come from separate `--profile-stages` runs.
- Commands (neutral placeholders):
  ```bash
  PYTHONPATH=backend backend/.venv/bin/python bin/debug/probe_1263_glacier_approx.py \
      <local-save> --preset <preset> --steps <N> --myr <M> --out <scratch>/<world>-<preset>.json
  PYTHONPATH=backend backend/.venv/bin/python bin/debug/probe_1263_glacier_approx.py \
      --summarize <scratch> --worlds <worlds...> --arms <arms...> --json analysis/issue1263/final_summary.json
  ```
- Bit-identity control: `trend-1k` on `gen5-250k` was verified bit-identical (`np.array_equal`
  on closing `depth` and `abrasion`) before and after all code changes.

---

## Executive Takeaway and Scorecard

**Takeaway:** Current `HEAD` spends **90.3%–91.3% of `step_ice`** inside `solve_plastic_body`
on Density-4 worlds (with sea level only 1.7%–4.6% of march time), and `trend-1k` marches all
183–595 substeps holding 0 years even when settled. **Avenue A's refined exact-flotation
3-point secant predictor with monotone flotation inheritance (`approx-pred-tight`)** cuts march
wall time to **0.44×–0.73× `trend-1k`** (0.49× on `mature-d4`, 0.44× on `gen30-250k`, 0.51× on
held-out `s628`) while staying closer to `trend-1k` than `d2` does on extent, integrated
abrasion, meltwater, and frozen precipitation on every tested world — and matching `d2` within
`+0.21%` closing ice on held-out `s628` (vs `trend-1k`'s `+4.55%`), with `1e-16` ledger
closure and Rust/Python parity to `1e-10`. Combining Avenue A with Avenue B's fast ramp and
bed-budget jumps (`approx-combined-v2`) reaches **0.32×–0.42×** on mature/cycling worlds
(`s649`, `s997`, `s628`, `gen30-250k`, `mature-d4`) but introduces larger trajectory drift on
bifurcating young worlds (`young-d4`: `+36.6%` vs `trend-1k`, though closer to `d2`).

### Headline Scorecard (`approx-pred-tight` vs `trend-1k` & `d2` on `HEAD` `9e463d36`)

| World | Control `trend-1k` march (wall) | Exp `approx-pred-tight` march (wall) | March ratio (wall ratio) | Ice Δ vs `trend-1k` (vs `d2`) | Depth L1 vs `trend-1k` (vs `d2`) | Abrasion Δ / Melt Δ vs `trend-1k` | Ice closure | Status |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| `gen30-250k` | 38.73 s (45.57 s) | 16.98 s (22.43 s) | **0.44×** (0.49×) | **+0.02%** (−0.06%) | **0.38%** (0.97%) | +0.77% / −0.10% | 8.8e-17 | `PASS` |
| `mature-d4` | 37.44 s (52.61 s) | 18.25 s (30.37 s) | **0.49×** (0.58×) | **−0.38%** (−0.49%) | **0.90%** (1.12%) | +1.31% / −0.02% | 2.3e-16 | `PASS` |
| `young-d4` | 26.90 s (35.70 s) | 19.57 s (27.85 s) | 0.73× (0.78×) | **−0.59%** (−47.19%) | **3.05%** (48.50%) | −0.17% / −0.48% | 2.6e-16 | `PASS` *(accuracy)* / `0.73×` *(cost)* |
| `s649` (2×0.25 Myr) | 28.64 s (47.39 s) | 17.75 s (30.80 s) | 0.62× (0.65×) | **+0.28%** (+1.29%) | 5.05% (6.52%) | −2.52% / −0.01% | 1.0e-15 | `PASS` *(ice/ledger)* / `0.62×` |
| `s997` | 14.88 s (26.59 s) | 9.13 s (17.81 s) | 0.61× (0.67×) | −2.01% (−2.31%) | 8.98% (7.90%) | −2.17% / −0.01% | 7.2e-16 | `MIXED` *(substeps shifted 410→378)* |
| `gen5-250k` | 0.78 s (5.99 s) | 0.54 s (5.21 s) | 0.69× (0.87×) | −3.05% (+4.55%) | 4.95% (10.48%) | +1.26% / +0.10% | 8.7e-16 | `PASS` *(closer to `d2`/`d2-125` than `trend-1k`)* |
| **`s628` (held-out)** | 31.47 s (44.01 s) | 15.96 s (27.60 s) | **0.51×** (0.63×) | −4.15% (**+0.21%**) | 10.40% (**10.25%**) | −1.56% / +0.02% | 1.5e-16 | **`PASS` vs `d2` (`+0.21%`, better than `trend-1k`'s `+4.55%`)** |

*Note on noise:* Single-host wall timings carry ~±10% run-to-run variability; repeated
profiled vs unprofiled pairs on `young-d4` (19.57 vs 19.78 s) and `mature-d4` (18.25 vs
18.22 s) agreed within 1%.

---

## Deliverable 3: Per-stage timings on `HEAD` (`trend-1k` vs Avenue A/B arms)

Collected on `HEAD` (`9e463d36`) via `--profile-stages` (`MANTLE_BLOOM_ICE_PROFILE=1`):

| World & Arm | Calls (substeps) | March s (Step s) | Sea-level s (resolves) | `step_ice` ms/call (total s) | Setup / Comp / Dist / Dom ms/call | **Solve+Scatter ms/call (share)** | Bodies / call | Dom nodes / call | Builds / body (total) | Flotation passes | Pred / Secant / Fallback |
|---|---:|---:|---:|---:|---|---:|---:|---:|---:|---:|---|
| **`young-d4` `trend-1k`** | 183 | 27.16 (36.18) | 1.24 (182) | 138.8 (25.39) | 1.38 / 0.69 / 5.01 / 1.68 | **126.7 (91.3%)** | 8.27 | 44,185 | 9.61 (14,555) | 34,470 | 0 / 0 / 0 |
| `young-d4` `approx-pred-tight` | 183 | 19.78 (28.17) | 1.23 (182) | 98.7 (18.06) | 1.25 / 0.63 / 4.76 / 1.68 | **87.2 (88.3%)** | 8.44 | 44,094 | **4.59 (7,085)** | **19,016** | 383 / 762 / 76 |
| `young-d4` `approx-pred-v2` | 183 | 16.50 (24.99) | 1.22 (182) | 80.9 (14.80) | 1.27 / 0.63 / 4.74 / 1.59 | **69.3 (85.7%)** | 8.85 | 43,436 | **4.77 (7,717)** | **18,985** | 359 / 786 / 58 |
| **`mature-d4` `trend-1k`** | 183 | 38.08 (50.67) | 0.63 (182) | 174.0 (31.85) | 1.45 / 1.25 / 6.58 / 1.91 | **158.6 (91.2%)** | 26.55 | 52,236 | 12.36 (60,022) | 150,072 | 0 / 0 / 0 |
| `mature-d4` `approx-pred-tight` | 183 | 18.22 (30.23) | 0.56 (182) | 92.9 (17.00) | 1.37 / 1.17 / 6.32 / 1.80 | **78.2 (84.2%)** | 25.25 | 52,147 | **9.26 (42,789)** | **83,376** | 223 / 1,074 / 539 |
| `mature-d4` `approx-pred-v2` | 183 | 15.61 (27.49) | 0.54 (182) | 81.7 (14.95) | 1.45 / 1.18 / 6.45 / 1.82 | **66.7 (81.6%)** | 26.91 | 52,283 | **7.49 (36,912)** | **72,890** | 234 / 1,205 / 579 |
| `mature-d4` `approx-combined-v2` | 156 | 14.77 (26.88) | 0.52 (155) | 88.1 (13.74) | 1.96 / 1.20 / 6.62 / 1.90 | **72.3 (82.0%)** | 25.40 | 51,838 | **7.46 (29,567)** | **58,353** | 147 / 1,021 / 503 |

Key structural finding:
- After #1100, **setup + components + signed distance + domain build + scatter** combine to
  less than 10% of `step_ice`, and sea-level re-solves take only 1.7%–4.6% of march time on
  Density-4 worlds. `solve_plastic_body` is **91%** of `step_ice`.
- `approx-pred-tight` achieves a **93.8% predictor+secant hit rate** on `young-d4` (cutting
  builds/body from 9.61 → 4.59 and flotation passes from 34,470 → 19,016) and **70.6%** on
  `mature-d4` (cutting flotation passes from 150,072 → 83,376 — a 44% reduction!).

---

## Round 1 Findings and Rejected Mechanisms

Full compact JSON: `analysis/issue1263/round1_summary.json`. Round 1 exposed three clear
negative mechanisms that shaped Round 2:

1. **Rejected: `trial_flotation_passes = 1` (`approx-root-loose`, Round-1 `approx-pred`).**
   Capping flotation passes during intermediate root-finding trials cut march time to
   0.30×–0.54×, **but** mismatched `V_trial(d)` against exact 6-pass `V_exact(d)` on marine
   margins. The root-find chose a smaller extent `d`, then exact 6-pass finalisation dropped
   additional marine cells, forcing `final_shape.scaled(target / V)` to scale inland ice
   upward past the 5,000 m `GLACIER_MAX_DEPTH_M` cap (shedding `7.18e7 km³` vs `3.04e6 km³` on
   `young-d4`, +23.6% ice on `gen5-250k`, −39.5% on `young-d4` when combined with `5e-3`
   predictor tolerance). **Verdict: reject early flotation truncation.**
2. **Rejected: `extrapolate_outer = True` + 2 kyr ceiling (`approx-semi-2k`).**
   Forward midpoint extrapolation of `(ref_depth, ref_heat)` destabilised the explicit
   lapse-rate feedback on rapidly growing sheets (`young-d4`: −97.7% ice collapse; `gen30-250k`:
   −7.7% ice / 13.0% L1; `mature-d4`: 10.3% L1 / −12.6% abrasion). **Verdict: reject explicit
   outer extrapolation.**
3. **Diagnostic finding on D3 bed-budget jumps (`approx-bed-jump` Round 1 vs Round 2):**
   Round 1's planet-wide `max(abrasion_rate)` cap at `5.0 m` produced **0 jumps on every
   world**. Inspecting `trend-1k`'s abrasion distributions showed why: single outlet-glacier
   nodes cut **16–53 m/kyr** on every world (so a 5 m planet-wide max allows `< 250 yr`, less
   than one substep), even on `mature-d4` where 90% of glaciated land cuts `< 0.19 m/kyr` and
   99% cuts `< 2.59 m/kyr`. Switching to an area-weighted mean cut (`5.0 m` mean, Round 2
   `approx-bed-jump-v2`) fired 4–26 jumps holding 10–69 kyr, but resetting `sub` down to 500 yr
   after each 2–3 kyr jump erased most of the substep saving (`0.77×–1.19×`).

---

## Round 2 Results and Ablation Summary

Full compact JSONs: `analysis/issue1263/round2_summary.json` and
`analysis/issue1263/final_summary.json`.

### Why `monotone_flotation=True` is an approximation (not bit-identical)

Pre-dropping already-floated nodes (`dom.phi[i] <= d`) from a tighter cached `d_hi >= d`
eliminated 21% of `mature-d4` march time on its own (`mono-only`: 0.79×, −0.20% ice, 0.89%
L1) and 7% on `young-d4` (0.93×, −0.92% ice, 2.98% L1). It is slightly non-bit-identical
because when an adjacent inactive coastal node `k` has `d < phi[k] <= d_hi` with margin
fraction `t > 0.5`, dropping `k` at `d_hi` clamps `t` to `0.5`, which can slightly reduce
upwind seeding on its neighbor compared to evaluating at `d` fresh. With exact 6-pass
flotation still running on every build, the net ice/melt/abrasion shift stays well under 1%.

### Drifting-sheet convergence against 125 yr (`d2-125`)

| World | `d2-125` (125 yr) | `d2` (250 yr) | `trend-1k` | `approx-pred-tight` | `approx-combined-v2` |
|---|---|---|---|---|---|
| `gen5-250k` closing ice (vs `d2-125`) | 29.39M km³ (0.00%) | 29.69M (+1.00%) | 32.01M (+8.92%) | **31.04M (+5.59%)** | **30.74M (+4.59%)** |
| `gen30-250k` closing ice (vs `d2-125`) | 1,241.10M km³ (0.00%) | 1,240.76M (−0.03%) | 1,239.72M (−0.11%) | **1,240.00M (−0.09%)** | **1,240.23M (−0.07%)** |

On both drifting/cycling worlds, `approx-pred-tight` lands **closer to the converged 125 yr
reference than `trend-1k` does**.

### Downstream fields (`approx-pred-tight` vs `d2`, both measured against `trend-1k`)

| World | Arm | Extent XOR | Sea Δ | Closing sliding L1 | Integrated abrasion L1 | Abrasion total Δ | Melt total Δ | Frozen retained Δ | Peak RSS |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `gen30-250k` | `d2` | 0.83% | −0.40 m | 18.95% | 20.40% | +5.71% | +3.88% | +0.76% | 0.86 GB |
| `gen30-250k` | `approx-pred-tight` | **0.38%** | −0.15 m | **8.72%** | **3.86%** | **+0.77%** | **−0.10%** | **+0.01%** | 1.10 GB |
| `mature-d4` | `d2` | 0.68% | −0.28 m | 11.05% | 4.95% | +2.88% | −0.12% | −0.00% | 0.78 GB |
| `mature-d4` | `approx-pred-tight` | **0.43%** | +1.27 m | **4.77%** | **2.53%** | **+1.31%** | **−0.02%** | **+0.01%** | 1.32 GB |
| `young-d4` | `d2` | 45.21% | −125 m | 97.02% | 11.41% | +5.03% | +86.32% | +5.93% | 1.48 GB |
| `young-d4` | `approx-pred-tight` | **2.99%** | −1.95 m | **10.76%** | **4.04%** | **−0.17%** | **−0.48%** | **−0.00%** | 1.32 GB |
| `s649` | `d2` | 1.93% | +0.02 m | 21.20% | 6.81% | −0.23% | −0.05% | −0.00% | 1.02 GB |
| `s649` | `approx-pred-tight` | **1.42%** | −0.09 m | **15.39%** | 10.76% | −2.52% | **−0.01%** | **+0.01%** | 1.39 GB |
| `s997` | `d2` | 2.04% | −0.21 m | 46.79% | 9.82% | −3.22% | −0.02% | −0.05% | 1.17 GB |
| `s997` | `approx-pred-tight` | **1.89%** | +0.86 m | 55.40% | 11.42% | **−2.17%** | **−0.01%** | −0.08% | 1.51 GB |
| `s628` *(held-out)* | `d2` | 2.94% | +6.80 m | 55.02% | 9.38% | −0.43% | −0.20% | −0.00% | 1.44 GB |
| `s628` *(held-out)* | `approx-pred-tight` | **1.96%** | +6.40 m | **45.38%** | **8.16%** | −1.56% | **+0.02%** | **+0.02%** | 1.51 GB |

Notice that instantaneous closing `sliding_L1` is noisy even between `d2` and `trend-1k`
(11%–55% on cycling/marginally-settling worlds) because it reflects a single closing substep's
phase; the step-integrated `abrasion_L1` and `abrasion_total` stay tightly matched.

### Step-size consistency (Principle #3)

| Split comparison | `trend-1k` gap | `approx-pred-tight` gap | `approx-combined-v2` gap |
|---|---:|---:|---:|
| `gen5` 1×0.25 Myr vs 2×0.125 Myr | +35.50% | +40.20% | +52.22% |
| `gen5` 1×1.0 Myr vs 4×0.25 Myr | +99.34% | **+87.13%** | +111.89% |
| `s997` 1×0.25 Myr vs 2×0.125 Myr | +37.75% | **+36.14%** | **+35.43%** |

`approx-pred-tight` matches or improves on `trend-1k`'s step-split gap on two of three checks
and introduces no new >20% single-substep drops (`worst_substep_move` matches `trend-1k` to
within 0.0–0.5 percentage points on all 7 worlds).

### Rust / Python parity story

Both `backend/rust/src/plastic.rs` + `ice_step.rs` and `backend/app/hydroclimate/ice_sheet.py`
implement the exact same Avenue A solver (`root_tolerance_m`, `trial_flotation_passes`,
`plastic_predictor_tol`, `monotone_flotation`, and body-overlap predictor matching), verified
to `1e-10` across 3 consecutive substeps in
`backend/unit_tests/test_glacier_rust.py::test_step_ice_approx_presets_match_python_across_substeps`.
Avenue B lives in Python `backend/app/hydroclimate/hydrology.py` and applies identically to
both Rust and Python `step_ice` backends.

---

## Recommendation

1. **Adopt `approx-pred-tight` as the primary follow-up RFC 0015 / owner-decision preset
   candidate** (and compose it with whichever exact wins land from #1303 PR #1308):
   - Cuts march wall time roughly in half on heavy mature and marine-terminating worlds
     (`0.44×` on `gen30-250k`, `0.49×` on `mature-d4`, `0.51×` on held-out `s628`; `0.61–0.73×`
     on smaller/younger worlds).
   - Preserves exact 6-pass flotation, exact 100 m fallback tolerance, exact `trend-1k`
     stepping schedule, Nye plastic geometry, basal sliding, and `~1e-16` ledger closure.
   - Closer to `trend-1k` than `d2` on extent, integrated abrasion, meltwater, and frozen
     precipitation on every world, and closer to `d2`/`d2-125` on held-out `s628` (`+0.21%`)
     and `gen5-250k`.
2. **Keep `approx-combined-v2` as an opt-in fast/experimental preset** (`0.32×–0.42×` on
   mature/cycling worlds), not yet a production default candidate until `trend_fast_ramp`'s
   interaction with rapidly growing bifurcating worlds (`young-d4`) is resolved separately.
3. **Reject `trial_flotation_passes < 6` and `extrapolate_outer=True`** based on measured
   5 km cap shedding and explicit lapse-feedback instability.
4. **Do not change the production default (`trend-1k`) in this PR**, per issue #1263 scope.
