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

## Interface results

**The two largest rotation spikes involved oceanic fragments pulling away from oceanic
neighbors.** At their fastest nodes the opening component was about eight to ten times
the sideways component. Another case shows fast sideways motion beside a different
plate from the one bearing a solved normal load. A single friction coefficient applied
to every near neighbor would blur these distinctions.

### What the rock moved against

The rows are the four maxima of speed **at occupied nodes**. Rates are cm/yr. Motion
relative to the named neighbor is evaluated at the fastest node. Positive closing means
approach and negative closing means separation. Each of these four samples uses a
mapped front normal. The mantle column reports the largest basal slip anywhere on the
plate, which may occur elsewhere.

| Seed, step | Plate → neighbor | Local crust types | Node speed | Closing | Sideways | Peak slip over mantle |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| 326494039, 404 | 130 → 126 | oceanic / oceanic | 98.72 | −97.61 | 12.30 | 84.77 |
| 580014012, 93 | 8 → 3 | oceanic / oceanic | 56.63 | −57.42 | 5.69 | 56.10 |
| 111065103, 127 | 10 → 37 | continental / oceanic | 60.03 | +3.52 | 54.65 | 42.04 |
| 748935664, 491 | 129 → 127 | oceanic / oceanic | 37.28 | +10.59 | 28.77 | 34.43 |

- **130.** All six samples facing 126 were opening. One approached 147 with 42.69
  cm/yr of estimated sideways motion, using the nearest-node direction because no
  matching front normal was available. No bounded normal load was recorded on 130.
- **8.** All six samples faced 3 and opened. All had mapped normals. No bounded normal
  load was recorded on 8. Both 8 and 130 disappeared before the next solve.
- **10.** Of 63 near-boundary samples, 57 were continental against oceanic and six
  oceanic against oceanic. The neighbors were 8, 11, 27 and 37. All 63 had mapped
  normals. The bounded normal response reached its capacity of 6.53 × 10¹¹ N/m
  against **11**, with 55.1 cm/yr of closing in the solver constraint. Plate **37**
  was the neighbor at maximum sideways speed. The observation supplies no measured
  clamping pressure for that sliding point.
- **129.** Fourteen samples faced 91, seven faced 127 and seven faced 138. All were
  oceanic on both sides. Fourteen were opening. Seven lacked a mapped normal,
  including the largest estimated sideways speed of 41.99 cm/yr facing 91.
  No bounded normal load was recorded on 129. It retained six nodes at step 492.

These are crust tags at corresponding nodes, not measured mineralogy or a resolved
fault plane. In the [compact results](interfaces.json), `land` denotes continental
crust regardless of elevation. The sign of opening here uses the newly solved motion.
The solver's incoming classifications can differ. The normal response list combines
blocked collision and initiation rows. An empty list cannot exclude other drag terms.

### Where the mechanical power goes

| Plate | Ridge power on plate (GW) | Basal power on plate (GW) | Inferred basal dissipation (GW) | Mean flux at base (mW/m²) |
| ---: | ---: | ---: | ---: | ---: |
| 130 | +28.53 | −28.53 | 24.39 | 220.45 |
| 8 | +10.86 | −10.86 | 10.75 | 97.99 |
| 10 | +104.48 | −68.93 | 52.17 | 49.37 |
| 129 | +22.55 | −22.53 | 20.19 | 42.55 |

Ridge power is Σ **F**ridge · **v**plate using the actual driving mask. At the peaks
on 130 and 8, ridge and basal powers on the fragment cancel to within 0.03 W.
Their small net power is consistent with a quasi-static balance. It cannot establish
that the ridge force is correctly normalized or persists for the entire step.

The basal traction is proportional to **w** = **v**plate − **v**mantle. Work on the plate
alone is −Σ (η/d) A **w** · **v**plate. Dissipation is Σ (η/d) A ‖**w**‖², including
the opposite reaction on the moving mantle. This estimate uses the actual mantle
snapshot and the existing 5 × 10¹⁴ Pa s/m coefficient. The difference is mechanical
exchange with the mantle. For plate 130 the mantle gains about 4.14 GW. Plate 10's
other forces matter, so the first two columns alone do not close its budget.
These powers are instantaneous. They are neither stored heat in the current model
nor predictions of surface heat flow, temperature, melting or earthquake yield.

### Checks and limits

Both preselected remnants passed all three descriptive predictions. Oceanic pairs
accounted for 7/7 and 6/6 samples, basal slip exceeded 30 cm/yr, and basal dissipation
exceeded 0.01 W/m². Both also had a majority of opening samples. The other two cases
demonstrate why an opening-only model would be incomplete. These are selected events,
not estimates of global prevalence or an intervention test.

The [observer](../../bin/debug/trace_plate_interfaces.py) ran on model `b11f374caa22`.
Run from generation through the step following the peak, in order 580014012,
111065103, 326494039, 748935664. Use one process at a time and check memory before
each. Some runs overlapped other jobs. Timing is not compared. Raw captures are
local only. SHA-256 digests are in the compact results. The original rate digests
are for uncompressed JSON lines.

```sh
out="$HOME/mantle-bloom-captures/issue-494"
for seed in 580014012 111065103 326494039 748935664
do
  python3 bin/compute_budget.py check --run sim --gb 2 || break
  PYTHONPATH=backend backend/.venv/bin/python bin/debug/trace_plate_interfaces.py \
    "$seed" "$out/interfaces-$seed.jsonl" || break
  (cd "$out" && shasum -a 256 "interfaces-$seed.jsonl" >> SHA256SUMS)
done
python3 bin/debug/summarize_plate_interfaces.py "$out" > analysis/issue494/interfaces.json
```

The [summary check](../../bin/debug/summarize_plate_interfaces.py) verified all 12
plate-presence observations and, where present, node counts, maximum node and relative
speeds, sample counts, normal/tangential decomposition and basal flux times area.
The original peaks matched within 10⁻⁸ relative and all replayed solves converged.
The observer records solver inputs without writing to the world. We did not compare a
full serialized state hash or measure substep contact lifetimes. One Myr reproduces
these events but cannot establish timestep robustness.
