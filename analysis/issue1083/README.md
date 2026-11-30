# RFC 0022 G1: Rust seasonal-wind readiness

**Status: in progress.** This is a static synthetic-world diagnostic for G1, with no tectonic
step size. It evaluates the W1 Rust prototype in `backend/rust/src/climate_wind.rs`; it does
not connect the prototype to `compute_climate` or alter saved-world state.

The current design addresses the RFC's wind-related violations of **Principle 3** (aggregate
fast atmospheric processes over long tectonic steps), **Principle 5** (keep physical units
explicit), and **Principle 8** (let wind, roughness, and ridge blocking follow their own
physics). The existing production path remains unchanged until the later integration phase.

## Reproduction

From the repository root, after `./bin/setup.sh`:

```bash
backend/.venv/bin/python bin/debug/rfc0022_wind_readiness.py \
  --out analysis/issue1083/wind-readiness.json
backend/.venv/bin/python -m pytest -n 0 backend/unit_tests/test_climate_wind.py
cd backend/rust && cargo test --locked climate_wind
```

The benchmark uses an idealized 360 × 720 grid with two broad continents, lowland terrain and
a synthetic 2,800 m ridge. It evaluates four declinations (`-0.409, 0, +0.409, 0` radians)
and reports the median of three four-season calls. The four seasonal kernels run concurrently
from Python; each call releases the GIL and uses Rayon for its grid passes. This is a readiness
prototype measurement, not a comparison against a production climate baseline. It has no
seed or external data dependency.

## Current W1 results

The recorded run is in [`wind-readiness.json`](wind-readiness.json):

| Check | Result | G1 target | Reading |
|---|---:|---:|---|
| Four-season density-4 runtime | 0.0254 s median (0.0220–0.0255 s) | < 0.04 s | Pass for kernel batch; input construction excluded |
| Tropical eastward wind, each hemisphere | −5.80 m/s | Easterly direction | Pass |
| Mid-latitude eastward wind, each hemisphere | +3.73 m/s | Westerly direction | Pass |
| Ocean effective scalar speed | mean 4.32, median 4.09 m/s; p10–p90 1.95–6.50 | 4–12 m/s | Mean in range; full grid-cell range 1.51–18.43 |
| Lowland mid-latitude speed | mean 3.64, median 3.82 m/s; p10–p90 2.49–4.38 | 2.5–5.5 m/s | Mean in range; lower tail falls below 2.5 |
| Seasonal ITCZ pressure minimum | −5.75°, +0.25°, +5.75°, +0.25° | Smooth seasonal migration | Pass in this synthetic test |
| Maximum relative drag residual | 1.00 × 10⁻¹³ | < 1 × 10⁻¹² | Pass for pre-blocking balance |
| Equatorial flow, seasonal reversal and ridge blocking | Focused Python tests pass | Continuous convergence, monsoon reversal, low/high Froude response | Pass for the synthetic tests |

The circulation values are cosine-latitude-weighted signed zonal means. The speed distributions need a final interpretation because the gate does not specify whether
the ranges apply to every cell or to a regional summary. W1's synthetic regime tests cover
easterly trades, westerly flow, equatorial convergence, a thermal monsoon reversal, low-ridge
non-blocking, and high-ridge slowing. `#1078`'s matched ERA5 results remain a non-blocking
scorecard; its history is in
[issue #1078](https://github.com/adubey/mantle-bloom/issues/1078) and
[reviewed diagnostic PR #1079](https://github.com/adubey/mantle-bloom/pull/1079).

## Gate disposition

G1 is **not marked passed yet**. This run establishes that W1 is a viable candidate under the
synthetic circulation tests and runtime limit. The full gate issue [#1083](https://github.com/adubey/mantle-bloom/issues/1083)
remains open while the speed-range statistic is settled, the historical scorecard is recorded,
and the W2/W3 fallback disposition is documented. Do not start G2 until G1 is resolved under
the accepted RFC criteria.

Claude's review identified further limitations: the residual measures the momentum balance
before blocking; polar smoothing clamps rows and floors cosine; seasonal thermal inputs are
synthetic rather than the RFC's insolation-based pipeline; and the ITCZ trough migrates
±5.75° despite the prescribed ±12.9° shift. Timing excludes temperature construction and
uses four concurrent calls on the global Rayon pool. It does not establish full pipeline
runtime or a matched ERA5 scorecard for this W1 candidate. The benchmark now applies land
lapse cooling before conversion back to sea level, and the eddy closure uses the RFC's
starting tropical and storm-track values. Pressure-belt amplitudes were increased by 50%
after the gradient correction; this is a synthetic calibration, not an observational fit.
