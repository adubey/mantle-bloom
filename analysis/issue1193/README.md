# Hydrology kernels outside the world import cycle (#1193)

The three extracted modules are outside the largest mutually importing group. The group
itself remains 47 modules, and each kernel edit still reaches its real world-step consumers.
Selection narrows only slightly: this extraction does **not** make a routing edit select a
small suite or drop unrelated tectonics tests from the shared world group.

This is a structural refactor, with no changed physical law or simulation parameter. It
supports design principle 9 (verification at the equation and invariant boundary): direct
array contracts can now run without importing world orchestration. The checked invariant is
that leaf imports cannot reach the world group, while reverse dependency selection still
includes `test_hydrology_world`, `test_world_stepping` and `test_world_smoke`.

## Extraction and compatibility

| Module | Responsibility | Direct contracts |
|---|---|---|
| `hydroclimate.hydrology_routing` | Flow direction, DAG order, cycles, downstream transport, river reservoirs, discharge conversions, evaporation and river/source ledger records | 32 cases moved from `test_hydrology`, plus 15 existing native-parity cases in `test_routing_rust` |
| `hydroclimate.hydrology_ocean` | k-NN neighbour arrays, below-sea components and connected-ocean classification | 7 cases moved from `test_hydrology` |
| `hydroclimate.hydrology_seasonal` | Four annual sinusoid integrals | 3 cases moved from `test_hydrology` |

The old hydrology names remain available. `connected_ocean_mask` keeps its old signature
and passes hydrology's current thresholds into the leaf, retaining the threshold-patching
world tests. `_build_neighbor_graph(points, world=None)` remains the world adapter: it
passes the shared cached spatial index into the leaf rather than rebuilding it. The query
worker policy moves from `plates` to `spatial_index`; `plates` re-exports both names, so
worker counts and query results stay the same.

The routing and seasonal function/class ASTs are unchanged. Ocean adapts only graph input
and explicit threshold parameters. The routing records keep their fields and are re-exported
under the historical class names: both old pickle module paths and v5 manifest paths resolve.
Four new persistence cases exercise that resolution, and three fresh-process import cases
check that the leaves load without world, plates, climate, lakes, erosion or ice-sheet code.

Candidates intentionally left in hydrology:

- `meltwater_m3_per_yr` imports `ice_sheet` locally for its density ratio. Moving it unchanged
  would put the routing module back inside the large group; it remains with glacier coupling.
- `group_rivers`, `flow_segments` and their spill-path drawing/cache helpers consume
  `HydrologyFields`, which carries world/lake/ice state and save behavior. Their field
  contracts and shared `river_fixtures` stay in `test_hydrology`. Moving that state boundary
  is separate work from extracting supplied-array kernels.
- The fixed-catchment density check remains with hydrology's coupled contracts because it
  also checks erosion and channel-width responses. Its coverage is retained.

## Selection before and after

Pinned baseline: `9e666f7b2c` (the full commit is in [selection.json](selection.json)).
The baseline collects 3,340 cases in 158 files; the branch collects 3,347 in 162 files.
Every existing case name and parametrization is still collected; the seven additional cases
are the import and save-path guards above.

Counts include the new guards. “Before” means an edit to the original hydrology file, where
all extracted code previously lived. A new leaf path does not exist at the baseline.

| Edit | Before: files (cases) | After: files (cases) |
|---|---:|---:|
| `hydrology.py` | 100 (2,604) | 99 (2,551) |
| `hydrology_routing.py` | 100 (2,604) | 102 (2,601) |
| `hydrology_ocean.py` | 100 (2,604) | 101 (2,561) |
| `hydrology_seasonal.py` | 100 (2,604) | 101 (2,557) |

File counts increase for leaves because the direct contracts are now separate files. A
hydrology edit drops the 42 extracted contract cases and 15 native-routing cases, and gains
the four save-path guards. Each leaf adds its own direct contracts and the three import guards
back onto that shared consumer selection. Routing saves only three cases relative to the old
file after accounting for the new guards; it is still broad. No simulation runtime or CI
wall-time improvement is claimed.

Replaying the exact 30 changed-file lists in `analysis/issue1184/cohort.json` gives:

| Metric | Baseline | Branch |
|---|---:|---:|
| Median selected files | 101 | 100 |
| Median selected cases | 2,607.5 | 2,554.5 |
| Sum of selected cases over 30 PRs | 55,600 | 55,015 |

The compact JSON records the full group membership, every selected test file and its case
count for the four representative edits, and all 30 cohort rows. The diagnostic also asserts
that the leaves cannot reach the group, that their direct contract files do not import group
members, and that each edit still selects the three coupled world files named above.

## Reproduce

Use a task-specific detached baseline checkout at the pinned commit with its own setup.
`BASELINE` below is that checkout's root; `before.txt` and `after.txt` are local scratch files.

```bash
(cd "$BASELINE" && backend/.venv/bin/python -m pytest --collect-only -q backend/unit_tests) > before.txt
backend/.venv/bin/python -m pytest --collect-only -q backend/unit_tests > after.txt
backend/.venv/bin/python bin/debug/hydrology_leaf_selection.py \
    --baseline "$BASELINE" --baseline-collected before.txt --collected after.txt \
    --out analysis/issue1193/selection.json
```

For the existing human-readable graph and cohort table:

```bash
backend/.venv/bin/python bin/debug/affected_test_graph.py \
    --tree "$BASELINE" --collected before.txt --tree . --collected after.txt \
    --modules hydroclimate.hydrology hydroclimate.hydrology_routing \
        hydroclimate.hydrology_ocean hydroclimate.hydrology_seasonal \
    --cohort analysis/issue1184/cohort.json
```

## Validation

- Routing/ocean/seasonal contracts and native parity: 57 passed in 0.33 s, serially.
- Full backend suite: 3,347 passed at one worker under the owner's compute-budget override.
  This covers every affected test; concurrent simulation work means the elapsed time is not
  a comparable performance measurement.
- Ruff: passed. Vulture, knip and jscpd: passed, zero clones.
- Frontend and stress tests: not run; no frontend or physical-model change.
