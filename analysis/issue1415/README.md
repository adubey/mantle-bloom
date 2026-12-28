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
