# Issue 1043: Rust flow tracing and CFD kernels

## Atmospheric step check

The Numba implementation on `origin/main` (`f72aa7ef`) and the Rust implementation were
measured on the same 16 GB Apple Silicon machine, in separate worktrees and sequentially.
Both generated seed 1043 with six plates, node and climate density 0.5 and fluid density 1.0.
After one warm-up day, three consecutive one-day `step_atmosphere_cfd` calls were timed.
No other heavy runs were reported by the compute-budget check before either measurement.
This is a small warm-run microbenchmark, not a full-world replay; the samples include the
Python-to-Rust bridge and terrain-forcing setup.

| Implementation | One-day samples (s) | Median (s) |
| --- | --- | --- |
| Numba, `origin/main` | 0.2250, 0.2202, 0.2504 | 0.2250 |
| Rust, compact neighbor lists | 0.2135, 0.2116, 0.2146 | 0.2135 |

The Rust median is about 5% lower for this case; three samples on a shared machine do not
establish a general speedup. The unit comparison checks one day against Numba with a
relative tolerance of `2e-5` and absolute tolerance of `1e-5` for the four state arrays.
It is numerical parity at that tolerance, not bit-for-bit equality. Multi-step boundedness
checks exercise the native solver independently.

## Flow-arrow check

On the same machine and baseline, a 180 × 360 eastward field with a rectangular invalid
coastal region produced 107 arrows in both implementations. After one warm-up, three
full `trace_flow_arrows` calls took 0.05409, 0.05379, and 0.05375 s on Numba (median
0.05379 s), and 0.05338, 0.05253, and 0.05231 s on Rust (median 0.05253 s). This is
one synthetic field, not a general rendering benchmark. Unit tests compare the Rust and
Python traces for eastward and curved flow, with and without a coastline.
