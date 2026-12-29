# Extreme plate motion in four 500 Myr replays

[Issue #494](https://github.com/adubey/mantle-bloom/issues/494) still reproduces in the
plates-only model at `b11f374caa22`. Three seeds exceeded 100 cm/yr by the original
rotation metric. One seven-node remnant reached **98.7 cm/yr at an occupied node**.

**Scope.** Each generated world used density 1 and 500 steps of 1 Myr. Climate and erosion
were off during stepping. The [original G2 runs](../rfc0012/g2_timestep_500myr_1myr.json)
used coupled worlds. Erosion changes crustal thickness, and the two sets of worlds can
follow different trajectories. This checks whether extremes can occur today. It cannot
establish whether an intervening change increased their frequency or magnitude.

## Measurements

All speeds are in cm/yr. The last three columns give independent maxima over each run.

| Seed | G2 peak R‖ω‖ | Current peak R‖ω‖ | Fastest node | Fastest relative motion in boundary band |
| ---: | ---: | ---: | ---: | ---: |
| 326494039 | 66.1 | 363.6 | 98.7 | 116.5 |
| 748935664 | 152.6 | 58.1 | 37.3 | 44.6 |
| 580014012 | 5.0 | 332.8 | 56.6 | 74.3 |
| 111065103 | 9.4 | 131.7 | 60.0 | 67.7 |

The G2 diagnostic multiplies the solved angular speed by the planet radius. It gives the
linear speed 90° from the rotation pole, which can lie far outside the plate. At an occupied
node with unit position **x**, the speed is R‖ω × **x**‖. Within the solver's reach of a
neighbor, the probe also evaluates R‖(ω − ω_neighbor) × **x**‖ at that same point.
This extends the neighbor's rotation to the sampling node. Each side samples different
points, so their maxima can differ. This includes sliding and opening as well as closing.

## What happened at the rotation peaks

Steps start at 1. Step 404 solves the geometry at 403 Myr before rotation and deformation.

| Seed | Step | Plate | Nodes | Fastest node on that plate | Nodes at next solve |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 326494039 | 404 | 130 | 7 | 98.7 | absent |
| 748935664 | 492 | 129 | 6 | 9.2 | absent |
| 580014012 | 93 | 8 | 6 | 56.6 | absent |
| 111065103 | 127 | 10 | 64 | 60.0 | 70 |

- Plate 130 shrank from 13 to 11 to 7 nodes. Its fastest node accelerated from 16.7 to
  26.9 to 98.7 cm/yr. The largest relative rate was sampled from plate 147 facing plate 130.
- Plate 129 reached its fastest node speed a step before its rotation peak. From step 491 to
  492 it shrank from 28 to 6 nodes. Its fastest node slowed from 37.3 to 9.2 cm/yr even as
  R‖ω‖ rose from 54.5 to 58.1 cm/yr.
- Plate 10 survived. Its fastest node fell from 60.0 to 8.3 cm/yr on the next solve.

Using 66 cm/yr as a descriptive reference near the lower historical outlier, 49 of 91,664
plate observations exceeded it by R‖ω‖ across 47 of 2,000 steps. Of those 49, 47 plate IDs
were still present at the next solve. The two that disappeared gave the two largest peaks.
In 13 of the 49 observations every node on that plate moved at 15 cm/yr or less. Only one
step in the entire sample had any occupied node above 66 cm/yr. Neither reference speed
is a proposed model limit.

All 2,000 solves reported convergence. The largest ratio of residual to driving torque norm
was 1.08 × 10⁻¹³ or less. Ridge push had the largest driving torque magnitude in 34 of the
49 high-rate observations, including both peaks above 300. Neither of those two remnants
had overlap nodes or slab pull at the peak. Torque magnitudes alone cannot identify the
source of the spin or quantify work.

**Implication for #494.** Check how ridge push and rotational resistance scale as a fragment
loses nodes, and compare with a surviving case such as plate 10. Repeat around those events
with shorter steps. Under principles 5, 6, 8 and 9, a thermal response still requires a
deformation and energy budget. These kinematic measurements establish neither heating nor
melting.

## Reproduction

Run the [probe](../../bin/debug/probe_plate_rate_outliers.py) from the worktree root, once
per seed, using an empty capture directory and the compute-budget check before each run.

```sh
out="$HOME/mantle-bloom-captures/issue-494"
mkdir -p "$out"
for seed in 748935664 326494039 580014012 111065103
do
  python3 bin/compute_budget.py check --run sim --gb 7 || break
  PYTHONPATH=backend backend/.venv/bin/python bin/debug/probe_plate_rate_outliers.py \
    --plates-only --seed "$seed" --out "$out/plates-$seed.jsonl" || break
  (cd "$out" && shasum -a 256 "plates-$seed.jsonl" >> SHA256SUMS)
done
```

[Compact results](rates.json) include the maximizing observation for each metric, nearby
steps for each rotation peak, counts, residuals, peak RSS and trace checksums. The trace
includes machine timings, so checksums identify these captures only. Runs were serial,
with no competing runs listed by the budget check at launch. Peak RSS was 745–947 MiB.
On seed 748935664 the first solve matched a coupled first step across all motion fields.
A HEALPix neighbor warning appeared at generation in each run. All recorded diagnostics
serialized with nonfinite numbers disallowed.

## Interface measurements planned before the follow-up replay

Hold the model, seeds, density, climate switch, diagnostic flag and schedule above fixed.
Replay from generation through one step after the fastest occupied node for each seed.
Observe only the pre-rotation state at the peak and adjacent steps, using
[trace_plate_interfaces.py](../../bin/debug/trace_plate_interfaces.py).
No model perturbation. Use one Myr because the goal is to reproduce the named events.
This cannot establish convergence under changes in timestep.

The archived trace suggests the peaks on plates 130 and 8 mostly involve oceanic rock
moving over slower mantle. Expect at least half of each plate's near-boundary samples to
pair oceanic crust with oceanic crust, peak basal slip above 30 cm/yr, and basal dissipation
above 0.01 W/m² averaged over its footprint. Report signed closing and absolute sideways
motion against each neighbor from the **solved** rotations. If the majority of sampled
nodes are opening, a model relying only on compressive friction cannot explain the whole
event. Count samples for identification only, never as lengths for a traction integral.
Use plates 10 and 129 as contrasting cases. Require matching peak node speed within
1e-8 relative, converged solves, orthogonal speed decomposition, nonnegative basal
dissipation and unchanged input world evolution up to each event. A discrepancy invalidates
that attribution. The same deterministic inputs should give zero spread.
