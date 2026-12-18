# Test-suite durations: where the wall-clock goes

## Scope and method

Measured on this machine (16 GB, 10 cores, idle at each launch per
`bin/compute_budget.py check`) with the suites' own entry points, so worker
counts match normal use:

- Unit: `./bin/unit_test.sh --durations=250 --durations-min=1.0`
- Stress: `./bin/stress_test.sh --durations=250 --durations-min=1.0` (pending;
  this section will be filled from the same run)

Per-test durations come from pytest's `--durations` report. With xdist the
workers run concurrently, so individual durations carry parallel contention;
they are reliable for ranking and order of magnitude, not as exact serial
times. Raw rows are in `durations.json` next to this report.

## Unit suite

3,463 passed in 379.9 s wall (6m20s). The 250 listed phases (>= 1 s) sum to
995 worker-seconds: 954 call, 41 setup, ~0 teardown. Fixtures and setup are
not the problem; test bodies are.

Slowest tests (call phase):

| Test | s |
|---|---:|
| test_faults.py::test_spawning_is_deterministic_per_seed | 18.34 |
| test_faults.py::test_fault_mode_is_the_default_and_differs_from_boundary_mode | 15.87 |
| test_main.py::test_volcanoes_returns_well_formed_entries | 15.28 |
| test_atmosphere_cfd.py::test_rust_step_matches_python | 14.15 |
| test_faults.py::test_fault_systems_age_and_go_inactive | 13.00 |
| test_plates.py::test_deform_keeps_plate_overlap_bounded_not_runaway | 12.25 |
| test_faults.py::test_faults_spawn_boundary_hugging | 10.94 |
| test_faults.py::test_fault_systems_spawn_with_long_master_traces_and_strand_families | 10.80 |
| test_tuning_knobs.py::test_collision_uplift_amount_at_one_is_untuned | 10.46 |
| test_faults.py::test_earthquakes_prune_past_the_retention_window | 10.28 |
| test_render_routes.py::test_pipelined_animation_boundary_checkpoint_controls_and_failure_match_sequential | 10.21 |
| test_tuning_knobs.py::test_collision_uplift_reach_at_zero_thickens_less_than_its_own_default | 10.20 |

Per file (listed phases only): test_faults.py 166 s over 19 tests,
test_main.py 101 s over 29, test_persistence.py 91 s over 31,
test_erosion.py 83 s over 22, test_world_stepping.py 45 s over 13,
test_tuning_knobs.py 38 s over 6.

Patterns behind the slow end:

- Repeated generation plus many full steps. Faults determinism tests build
  the same world two or three times and step each copy 6-12 times at 1 Myr;
  the mode-comparison test steps both arms 10 times although it already
  asserts divergence after step 1.
- Paired-arm comparisons (tuning knobs, Rust-vs-Python) pay generation and
  stepping twice per assertion.
- Animation and persistence tests replay full step/render pipelines per case.

Relation to step size (measured separately on a generated world, seed 10):
with the unit suite's own defaults (no glacier march, one lake slice) a step
costs the same at 1 Myr and at 10 kyr (1.65 s vs 1.61 s), because climate is
priced per step call, not per year. Shortening steps therefore saves almost
nothing in this suite; cutting step *counts*, generation counts and duplicate
arms is where the time is.

## Stress suite

Pending the run above. Known in advance from focused measurement:
stress_tests/test_glacier_rust.py's two parity tests took 314 s and 11 s
under the new glacier `resolve` default in an earlier focused run (the 11 s
test settles and holds most of its step; the 314 s one does not).

## Whittle candidates

1. Faults determinism/mode tests: reduce 6-12 steps to the minimum that still
   shows determinism and divergence (asserted at step 1 in one case already).
2. Paired-arm tests that generate two worlds: share one generation where the
   arm is a flag flipped after generation, where semantics allow.
3. Any test whose step count is a round number with no assertion tied to the
   count: re-check against the assertion, not the habit.
4. Stress parity tests at 100 kyr: step size drives glacier-march substeps
   linearly under production flags (18.5 s vs 2.1 s for a 1 Myr vs 10 kyr step
   on a generated world), so candidates there save real time, at the cost of
   integration span.

## Applied (this session)

All targeted runs below were executed with the user-approved override while
the stress suite was still running, so absolute durations carry contention;
pass/fail and step counts are exact, and savings are order-of-magnitude.

- Rec 1 (fault step counts): spawning determinism 6 -> 3 steps, fault-mode
  comparison 10 -> 4 steps total, boundary-mode determinism 6 -> 3, fault-mode
  clean stepping 12 -> 6. All four pass. Fault-mode test: 12.2 s -> 4.8 s in
  comparable targeted runs.
- Rec 2 (shared generation): fault-mode test deepcopies one generation for
  its boundary arm; the tuning-knob helper caches one coarse generation per
  seed and deepcopies per arm; the erosion earthquake and channel-uplift
  tests deepcopy one seed-21 generation instead of generating two/three.
  Erosion tests: 7.6 s -> 4.8 s and 8.6 s -> 3.7 s.
- Rec 3 (round-number counts): the collision tuning trio went 6 -> 3 steps
  (about half the time, all pass); plate-overlap late sampling 10 -> 6 steps
  (12.3 s -> 7.5 s). Counts read as tied to their claim were left alone: the
  volcano test's 144 Myr horizon, overlap tracking's 10-step land bound (its
  comment states the stress run carries the regression), fault-system ageing
  and lock-up tests whose assertions need lifespans to expire.
- Rec 4 (parity step size): glacier Rust-vs-Python parity now steps 10 kyr
  instead of 100 kyr in both the unit coarse test (9.6 s -> 4.2 s, also
  sharing one generation) and the stress density-1 tests. Stress file total:
  55.6 s for both tests, against 314 s for the seed-1 test alone at 100 kyr
  in the earlier focused run; the seed-0 test is unchanged (~12 s) because it
  already settled and held at 100 kyr under the `resolve` default.

Verification: the five touched unit files pass in full (198 tests), the
stress glacier file passes (2 tests), and ruff is clean on all touched files.
The earlier glacier-default change and these test changes remain uncommitted.
