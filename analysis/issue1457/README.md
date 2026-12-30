# Isolating jam drag by plate pair

## Comparison recorded before replay

The three-plate test in `test_torque.py` shows the east neighbor towing a plate through
its west-side jam. With only the east neighbor moving at 4 cm/yr about the z axis, the
fastest occupied node moves at 1.241 cm/yr on `934a74e0` and zero on `9c6e0916`.
When the jammed west neighbor alone moves, those rates are 2.483 and 3.599 cm/yr.
With both neighbors moving they are 3.723 and 3.599. This is a transfer check,
with identical stationary input geometry and the pin velocities applied in the solve.

Does this explain the earliest extreme opening event in #494? Use seed 580014012
at density 1, 94 steps of 1 Myr, climate and erosion disabled. The previous
fastest-node observation occurred at step 93 on plate 8. Run detached `934a74e0`
first and `9c6e0916` second with the same observer. Compare the maximum over
all occupied nodes across the interval and report any change in the identity or
timing of the event, angular diagnostic, convergence and residual. Verify the control
reproduces 56.628814878 cm/yr within 1e-6. No expected stochastic spread for matching
inputs. Require convergence and normalized torque residual below 1e-8.

Expect little direct effect on this oceanic opening. A reduction greater than 20%
would warrant investigating how the intervention changed the trajectory. Compare
the same frozen geometry before interpreting any change as a direct mechanism.
A changed or missing plate ID at step 93 does not establish a fix. A single seed
and timestep cannot establish model validation or timestep robustness.

## Results

The fix stops an unrelated plate from towing rock through another pair's jam.
It leaves the original step 93 peak at 56.63 cm/yr when both solvers see the same
geometry. In a fresh run with the fix a different remnant reaches 58.55 cm/yr,
and typical motion increases substantially on this seed. **#494 remains open.**

| Metric (units) | Control (main @ 934a74e0) | Experiment (pair fix @ 9c6e0916) | Δ | Variability / Noise | Gate / Target | Status |
| --- | ---: | ---: | ---: | --- | --- | --- |
| Control peak reproduction error (cm/yr) | 1.90e-10 | — | — | deterministic | ≤ 1e-6 | PASS |
| Converged solves | 94/94 | 94/94 | 0 | deterministic | all | PASS |
| Max residual / driving torque | 1.075e-13 | 4.997e-14 | −5.75e-14 | numerical | < 1e-8 | PASS |
| Fastest occupied node (cm/yr) | 56.63 | 58.55 | +1.92 | different events | investigate a fall >20% | INCONCLUSIVE |
| Peak R‖ω‖ (cm/yr) | 332.80 | 591.28 | +258.48 | different events | descriptive | INCONCLUSIVE |
| Peak relative speed in band (cm/yr) | 74.31 | 83.51 | +9.20 | different events | descriptive | INCONCLUSIVE |
| Median of plate node medians (cm/yr) | 4.17 | 6.74 | +2.58 | one seed | exploratory | INCONCLUSIVE |

The control matches the earlier #494 measurement. Both replays used the same
1 Myr schedule to reproduce that event. Elapsed time and peak RSS were 137 s and
1,015 MiB for the control, 159 s and 1,056 MiB for the experiment. Runs were serial.
Timing is descriptive. The median gives each plate at each solve one vote,
including small fragments (2,419 observations versus 2,607). This exploratory
statistic rose by 62%. The shift warrants checking a wider cohort before inferring
that background speeds are realistic. These trajectories cannot establish a change
in the frequency of extreme events across seeds.

### What changed on identical rock?

Generation itself [uses plate motion](../../backend/app/world.py) to initialize
the world. Even step 1 differs. In a separate control replay we solved the same
pre-rotation world three times at steps 1, 92 and 93, in order of control, fix,
control. We advanced only the first solution. Both control observations matched
all plate rows in the independent control trace exactly. All solves converged.
The replay took 135 s to the final solve and peaked at 1,059 MiB.

| Control geometry | Plate 8 peak node (control → fix, cm/yr) | Largest change in a plate's peak (cm/yr) |
| --- | --- | --- |
| Step 1 | 0.167 → 0.097 | Plate 10, 3.404 → 7.827 |
| Step 92 | 25.001 → 25.001 | Plate 15, 4.654 → 13.380 |
| Step 93 | 56.629 → 56.629 | Plate 34, 3.426 → 10.706 |

At step 93 the change on plate 8 was below 1e-9 cm/yr. Its maximum relative
speed against plate 3 fell from 57.70 to 57.39 cm/yr as its neighbor moved
differently. This isolates the immediate effect of the correction. In the
independently evolved experiment the last observation of plate 8 was step 61.

### What moved fastest with the fix?

On steps 13–15 plate 10 shrank from 24 to 17 to 9 nodes and accelerated from
21.91 to 37.54 to 58.55 cm/yr at its fastest node. It was gone at step 16.
An additional 16-step trace (26 s, 1,007 MiB) reproduced the peak. All nine
nodes and their neighbors were oceanic. Five opened away from plate 14.
Four closed toward plate 1, including the fastest node at 59.63 cm/yr closing
and 7.14 cm/yr along strike. At the same instant the fastest sample taken
from plate 1 facing plate 10 reached 83.51 cm/yr at a different location.

The solver recorded zero overlap and zero subducting nodes on plate 10.
Its only bounded contact response was against 14, with zero load. There was
no recorded bounded response against 1. Mapped normals tell us how the plates
move relative to each other. They cannot establish compressive loading by
themselves. Check contact support and how long the driving force lasts before
assigning a frictional load here.

Ridge push supplied 11.19 GW and basal drag removed 11.19 GW of mechanical
power from plate 10. Relative motion against the moving mantle peaked at
52.72 cm/yr. The existing viscous law implies 9.71 GW of instantaneous
dissipation (59.24 mW/m² over the fragment). These are diagnostic estimates.
The trace cannot establish how much heat was retained or whether an earthquake
occurred. Integrating that rate over a full Myr would assume continuous support
for a fragment missing by the next solve.

## Reproduction

Use separate worktrees for control and experiment. Set `CONTROL_TREE`, `FIX_TREE`
and `RFC_TREE` to those roots and the checkout of the
[observers at 599a2e03](https://github.com/adubey/mantle-bloom/tree/599a2e03/bin/debug)
from [the #494 investigation](https://github.com/adubey/mantle-bloom/pull/1456).
The observers import each arm's own `app`. The frozen comparison loads the corrected
torque module alongside the control in the same interpreter. The only production
file that differs between arms is `backend/app/torque.py`. Use a fresh capture
directory. Follow the compute budget before each run and stop on WAIT.

<details>
<summary>Commands for the two trajectories and fixed-geometry checks</summary>

```sh
export FIX_TREE
set -e
out="$HOME/mantle-bloom-captures/issue-1457"
mkdir -p "$out"
for arm in issue-1457-baseline issue-1457; do
(
if [ "$arm" = issue-1457-baseline ]; then cd "$CONTROL_TREE"; else cd "$FIX_TREE"; fi
python3 bin/compute_budget.py check --run sim --gb 2
test ! -e "$out/$arm.jsonl"
PYTHONPATH=backend:"$RFC_TREE/bin/debug" backend/.venv/bin/python - > "$out/$arm.jsonl" <<'PY'
from unittest.mock import patch
import json, resource, time
from app import torque
from app.world import generate_world, step_world
from probe_plate_rate_outliers import measure_solve
start = time.monotonic()
world = generate_world(seed=580014012, node_density=1.0)
world.simulate_climate_biomes = False
with patch.object(torque, "solve_plates_quasistatic", measure_solve):
    for step in range(1, 95):
        rows = []
        step_world(world, 1e6, motion_diagnostics=rows)
        d, = rows
        assert d["solver_converged"] and d["step"] == step
        d["residual"] = d["residual_torque_norm_nm"]/d["driving_torque_norm_nm"]
        assert d["residual"] < 1e-8
        d["wall_seconds"] = time.monotonic()-start
        d["rss_mib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/2**20
        print(json.dumps(d, default=lambda v:v.item(), allow_nan=False),flush=True)
PY
cd "$out"
shasum -a 256 "$arm.jsonl" >> SHA256SUMS
wc -l "$arm.jsonl"
)
done

cd "$CONTROL_TREE"
out="$HOME/mantle-bloom-captures/issue-1457"
test ! -e "$out/frozen.jsonl"
python3 bin/compute_budget.py check --run sim --gb 3
PYTHONPATH=backend:"$RFC_TREE/bin/debug" backend/.venv/bin/python - > "$out/frozen.jsonl" <<'PY'
import importlib.util, json, os, resource, sys, time
from unittest.mock import patch
from app import torque
from app.world import generate_world, step_world
import probe_plate_rate_outliers as probe

spec = importlib.util.spec_from_file_location(
    "app.fixed_torque", os.environ["FIX_TREE"] + "/backend/app/torque.py")
fixed = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = fixed
spec.loader.exec_module(fixed)
start = time.monotonic()

def compare(world, *, diagnostics, **kwargs):
    if step not in (1, 92, 93):
        return probe.measure_solve(world, diagnostics=diagnostics, **kwargs)
    baseline = probe.measure_solve(world, diagnostics=diagnostics, **kwargs)
    result = {}
    with patch.object(probe, "torque", fixed), patch.object(probe, "solve", fixed.solve_plates_quasistatic):
        probe.measure_solve(world, diagnostics=result, **kwargs)
    check = {}
    probe.measure_solve(world, diagnostics=check, **kwargs)
    assert check["plate_rates_cm_per_yr"] == diagnostics["plate_rates_cm_per_yr"]
    for d in (diagnostics, result):
        assert d["solver_converged"]
        assert d["residual_torque_norm_nm"] / d["driving_torque_norm_nm"] < 1e-8
    row = dict(step=step, control=diagnostics, fixed=result,
               wall_seconds=time.monotonic()-start,
               rss_mib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/2**20)
    print(json.dumps(row, default=lambda v:v.item(), allow_nan=False), flush=True)
    return baseline

world = generate_world(seed=580014012, node_density=1.0)
world.simulate_climate_biomes = False
with patch.object(torque, "solve_plates_quasistatic", compare):
    for step in range(1, 94):
        step_world(world, 1e6, motion_diagnostics=[])
PY
cd "$out"
shasum -a 256 frozen.jsonl >> SHA256SUMS
shasum -a 256 -c SHA256SUMS

cd "$FIX_TREE"
set -e
out="$HOME/mantle-bloom-captures/issue-1457"
python3 bin/compute_budget.py check --run sim --gb 2
PYTHONPATH=backend:"$RFC_TREE/bin/debug" backend/.venv/bin/python - "$out/interfaces.jsonl" <<'PY'
import sys, resource, time
import trace_plate_interfaces as trace
start = time.monotonic()
trace.EVENTS[580014012] = (15, 10, 58.55284553164082)
with open(sys.argv[1], "x") as stream:
    trace.run(580014012, stream)
print(time.monotonic()-start, resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/2**20)
PY
cd "$out"
shasum -a 256 interfaces.jsonl >> SHA256SUMS
shasum -a 256 -c SHA256SUMS
sed -n '2,3p' interfaces.jsonl
```

</details>

[Compact measurements](comparison.json) include capture SHA-256s. Timing fields
make those hashes specific to the recorded runs. The RSS conversion above is
for macOS. World generation emitted the HEALPix neighbor warning. All traces
serialized with nonfinite numbers disallowed.
