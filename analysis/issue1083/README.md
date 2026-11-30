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
| Four-season density-4 runtime | 0.0365 s median (0.0335–0.0367 s) | < 0.04 s | Pass in this run; little headroom remains |
| Tropical eastward wind, each hemisphere | −4.16 m/s | Easterly direction | Pass |
| Mid-latitude eastward wind, each hemisphere | +2.58 m/s | Westerly direction | Pass |
| Ocean effective scalar speed | mean 5.08, median 5.04 m/s; p10–p90 3.78–6.25 | 4–12 m/s | Central distribution in range; full grid-cell range is 2.01–19.58 |
| Lowland mid-latitude speed | mean 3.11, median 2.73 m/s; p10–p90 1.67–4.12 | 2.5–5.5 m/s | Mean and median in range; lower tail falls below 2.5 |
| Seasonal ITCZ pressure minimum | −5.75°, +0.25°, +5.75°, +0.25° | Smooth seasonal migration | Pass in this synthetic test |
| Maximum relative drag residual | 9.99 × 10⁻¹⁴ | < 1 × 10⁻¹² | Pass |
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
