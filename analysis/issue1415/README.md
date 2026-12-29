# Volcanic source history on the melting lesson world

## Preregistered comparison

Principle 1 limits the record to observations at placement. Predict zero differing
checkpoints and no variability for deterministic state on the same machine. Any
difference fails. Runtime and peak RSS are descriptive, with one run per arm.

Use `melting-lesson.bloom` (seed 1789257378, 120 Myr, SHA-256
`74cc83be702702e95742801ecc21ce26f5fb6d7cd26f29cf36f24d5f4418e486`).
Compare detached main at `fbb7958b` with this branch. For each of `great_circle`
and `rift_lines` use 20 steps of one million years, climate off, diagnostics on.
Compare at load and after every step. Hash all surface fields except the new
`volcano_sources` byte, including visibility flags and activity countdowns.
Require the same geometry, topology, plume and magma inventories, events,
material ledgers, phase budget and water accounts. Require actual topology
changes, legacy vents with unknown origin at load, and both marker sources
recorded during each replay. Climate and hydrology feedback are outside this check.

Run the branch diagnostic for both arms with the corresponding interpreter and
`MANTLE_BLOOM_BACKEND` pointing to that arm's backend.

```sh
<python> bin/debug/volcano_marker_parity.py run --sources --load <save> \
  --split-method <method> --steps 20 --step-years 1000000 --checkpoint-every 1 \
  --arm <baseline-or-branch> --out <arm-directory>
<python> bin/debug/volcano_marker_parity.py compare <baseline-directory> <branch-directory>
```

## Results

All 42 comparisons matched the control exactly. In both runs, the branch
classified all 45,111 pre-existing vents as unknown at load and recorded both
marker sources during the following 20 Myr. The comparison supports keeping
observed history separate from the current tectonic setting.

| Metric | Control (main @ fbb7958b) | Experiment (sources @ 4e727d5e) | Δ | Variability / noise | Gate / target | Status |
|---|---:|---:|---:|---|---|---|
| great circle · matching checkpoints | 21 | 21 | 0 | deterministic | 21 of 21 | PASS |
| great circle · final markers (cells) | 813 | 813 | 0 | deterministic | identical | PASS |
| great circle · arc / tail evidence (cells) | unavailable | 515 / 298 | — | deterministic | both present | PASS |
| rift lines · matching checkpoints | 21 | 21 | 0 | deterministic | 21 of 21 | PASS |
| rift lines · final markers (cells) | 740 | 740 | 0 | deterministic | identical | PASS |
| rift lines · arc / tail evidence (cells) | unavailable | 457 / 283 | — | deterministic | both present | PASS |

The last great-circle frame had 54,119 physical vents and 813 display markers
after 712 plate topology revision changes, additions or removals. The rift-lines
frame had 53,109 vents and 740 markers after 634 such changes. At every checkpoint
the count of arc cells plus tail cells minus cells with both histories equalled
the marker count. No marker had an unknown origin. Vent histories can overlap.
For example, 18,478 great-circle vents carried known evidence and 36,552 carried
unknown evidence, so 911 retained both.

The one-million-year step exhausts even the longest ignition countdown. Neither
branch run had an active vent at a checkpoint. The paired active-vent test in
`test_volcanism.py` separately checks that changing source bits leaves eruption
effects and budgets unchanged. These runs cover one save and two split methods.

### Run notes

The first great-circle control stopped at load because the diagnostic could
not serialize an array in a pending magma parcel. After adding array handling
and a regression test, we ran all four arms with the same diagnostic. The
comparison now also checks that every step contains the diagnostic and water
accounts. In the original captures the marker transition counters from #1316
are unused placeholders. The table uses the recorded source bits.

| Split method | Control time (s) | Branch time (s) | Control peak RSS (MiB) | Branch peak RSS (MiB) |
|---|---:|---:|---:|---:|
| Great circle | 135.085 | 112.529 | 899.0 | 913.2 |
| Rift lines | 122.971 | 120.780 | 908.8 | 1,644.6 |

Other simulation work overlapped these runs, so the times do not establish a
speed difference. The extra byte per cell accounts for at most 131,491 bytes
of raw source values at the rift-lines checkpoints. This alone cannot explain
the observed peak RSS difference.
