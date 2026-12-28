# Refactoring at seams

A **seam** is a place where you can change behavior without editing the code that
uses it. To find one, finish this sentence with names from the codebase.

> I want to change **how removed points are recorded** without editing
> **how a plate breaks into fragments**.

The caller that supplies the recorder is where you make that choice. The fragment
algorithm can stay the same. This guide shows how to find that choice in Mantle-Bloom,
make it explicit and check that the default behavior survives the change.

See [Architecture](architecture.md) for the module map, [Interfaces between layers](simulation-model/interfaces.md)
for the physical quantities that move between systems and the [refactoring skill](../.agents/skills/refactoring/SKILL.md)
for the agent workflow.

For a focused review, try asking an agent to “Use the refactoring skill to trace
how geology gets river discharge. Propose the smallest seam and a test for it.
Leave the code unchanged.”

## Start with a caller

[Plate.defragment](../backend/app/plates.py) needs to report stranded points before
placement. It knows their world-frame coordinates and original plate ID. It has no use
for the simulation clock or the log retention limit. The argument that crosses this
boundary is a single function.

```python
record_removed_points: Callable[[np.ndarray, int], None]
```

[defragment_plates](../backend/app/merge_split.py) passes the bound method
`world.record_removed_points`. [World](../backend/app/world.py) timestamps and trims
the log. A test can supply a different recorder at the same call site.

```python
reports = []

def record(points_xyz, plate_id):
    reports.append((points_xyz.copy(), plate_id))

result = plate.defragment(next_id, connect_radius_rad, min_fragment_nodes, record)
assert result is not None  # This fixture has stranded nodes.
replacements, consumed, stranded = result
```

The copy belongs to this recorder because it keeps the observation for later.
[The fragmentation test](../backend/unit_tests/test_plates.py) uses a rotated plate
with two small lobes. It checks the single batch of reported points, their owner,
the returned fragments and the count of new IDs. A test that only counted calls
would miss a change from world coordinates to plate-local coordinates.

This is a useful stopping point. Another recorder can observe the same event without
a new branch in the algorithm. A class hierarchy for diagnostics would add little here.

## Choose the smallest contract that fits

| What varies | Form to try | Question to settle |
|---|---|---|
| One action or notification | A callable | When is it called, with whose data, and can it retain that data? |
| A few properties on a larger object | A read-only `Protocol` near the consumer | Which properties does this calculation read, and in what units? |
| A set of values that must agree | A value object or an existing result type | Which solve produced them, in what order, and who may mutate the arrays? |
| Several operations with shared semantics | A small protocol and adapters | Can every implementation honor every operation? |
| A decision repeated across callers | A function or factory at the point of selection | Who selects the implementation, owns its lifetime and invalidates it? |

If two callers simply repeat the same calculation, try a shared function first.
If an interface would list most of `World`, pick a smaller consumer.

State the ownership rule before sharing an array or taking a snapshot. Freezing
a dataclass prevents field reassignment but leaves mutable NumPy arrays writable.

## Examples in the code

### Read only the planetary inputs a calculation needs

[planet.py](../backend/app/planet.py) defines `PlanetRadius` and `PlanetGravity`
separately. `sphere_area_m2` needs radius alone, while `PlanetGeometry` combines
the two for calculations that need both. A world satisfies the protocols through
its existing attributes. A small object with the same fields works too.

[The standalone parameter test](../backend/unit_tests/test_planet.py) checks that
8,000 km becomes 8,000,000 m and compares the results with a world configured the
same way. Non-Earth inputs matter here. An implementation that silently read a
default could pass an Earth-only test. Keep the missing-input defaults covered too.

### Separate sampling from exact neighborhood searches

[NodeSampler.indices](../backend/app/node_sampling.py) accepts a batch of `(Q, 3)`
unit vectors and returns `(Q,)` source indices in query order, including duplicates.
A nonempty source accepts an empty query batch. The default KD-tree supplies exact
nearest nodes. HEALPix approximates them with a filled pixel grid.

```mermaid
flowchart LR
    Climate[Climate grid] --> S[NodeSampler]
    Maps[Resource maps] --> S
    S --> KD[SpatialIndex]
    S --> HP[HEALPix NodePixelIndex]
    Relief[Relief and hillshade] --> N[NeighborhoodIndex]
    N --> KD
```

The arrows show which implementation can serve each use. Relief needs an inclusive
radius search and hillshade needs several neighbors. Both use exact unit-sphere
chord distances even when the map uses HEALPix. Keeping `NeighborhoodIndex`
separate lets a sampler provide just the one operation it supports.

There is also a time boundary. Current terrain and a previous hydrology snapshot
can have equal node counts and different positions. They use separate caches.
[The climate test](../backend/unit_tests/test_climate.py) supplies different index
sequences for the two sources. [The sampling tests](../backend/unit_tests/test_node_sampling.py)
cover index reuse and invalidation. Compare each mode against its own reference
when refactoring. The two algorithms can legitimately disagree near coasts.

### Capture state while holding the lock

For the HTTP map path, [main.render](../backend/app/main.py) calls
[MapRenderer.prepare](../backend/app/render_image.py) with the session locked.
A detached snapshot can then be rendered after releasing the lock. If preparation
returns `None`, the route still protects access to the live world on the fallback
path. [The route test](../backend/unit_tests/test_render_routes.py) substitutes a
small renderer that checks the lock at both calls.

This contract separates the lifetime of the snapshot from that of the mutable
world. It leaves HTTP admission and cache policy with the route. Animation still
makes its own decision about parallel rendering.

### Choose the source of step progress

[WorldStepper.progress](../backend/app/world_stepper.py) returns an iterator of
progress and heartbeat messages. [main._step_progress](../backend/app/main.py)
selects an explicit stepper, the live stepper or an adapter over the replay log.
[The stepper test](../backend/unit_tests/test_main.py) passes a tiny stepper and a
marker object to check forwarding without generating a planet.

The source supplies messages. The consumer decides how to publish them and when
the step has finished. A streaming client can disconnect during an in-place step.
The route still has to finish driving the step and release the session safely.
Keep an integration test for that responsibility when changing the stream.

### Share one climate sample with hydrology

[Live erosion](../backend/app/hydroclimate/erosion.py) and [offline runs](../backend/app/hydroclimate/reservoir_run.py)
pass the same kind of sample to [solve_with_forcing](../backend/app/hydroclimate/hydrology.py).
`ClimateAtNodes` extends `HydrologyForcing` with wind, humidity and the sampled ocean mask.
Hydrology borrows the six forcing arrays in terrain node order for one solve. Both paths
use the same annual precipitation, seasonal amplitude and air temperature reference height.
[Initial drainage](../backend/app/initial_terrain.py) calls `compute_hydrology` directly
because its zero-duration bootstrap uses a separate drainage history.

### Keep river discharge with the erosion it drove

[The step driver](../backend/app/world.py) captures `ResourceFormationInputs` as soon as
erosion returns. [Geology](../backend/app/hydroclimate/geology.py) uses that step's ocean
mask, neighbours and discharge in m³/s even if a later operation replaces the hydrology
cache. It writes soil and deposits in routing order. The plates stay live so the shelf
calculation can still query distance to land after volcanism. Missing routing skips formation.

### Separate river incision demand from material removal

[Erosion](../backend/app/hydroclimate/erosion.py) asks a
[RiverIncisionModel](../backend/app/hydroclimate/river_incision.py) for the depth in metres
that rivers could cut. The [selector](../backend/app/hydroclimate/river_substeps.py) uses one
stream-power calculation by default. A multi-slice march can reroute flow as it cuts a
working copy of the terrain. It returns updated targets, discharge and additional notches.

Erosion applies those updates before deposition. It limits the cut against the available
rock and accounts for the sediment once. The [substitution test](../backend/unit_tests/test_erosion.py)
asks for more rock than a slope can supply. The [march tests](../backend/unit_tests/test_river_substeps.py)
check one-slice equivalence, rerouting and ledger closure.

## Check what improved

**Behavior.** Keep a small substitution test and a check of the production binding.
For physical calculations, name the relevant [design principle](design-principles.md)
and observable invariant. Compare the same inputs, seed, step schedule and units.
Changing a default, solve order, random draw or material transfer deserves a separate
model decision. Check [save compatibility](save-compatibility.md) when moving state.

**Structure.** Name the dependency that disappeared or the choice that moved to one
caller. For Python import changes, run the [graph diagnostic](../bin/debug/affected_test_graph.py)
from each checkout with the same module list. This command covers the first three
extractions and their consumers.

```bash
backend/.venv/bin/python bin/debug/affected_test_graph.py \
  --modules planet plates world hydroclimate.climate hydroclimate.hydrology render_image
```

[The milestone measurements](https://github.com/adubey/mantle-bloom/issues/1371#issuecomment-8130348640)
illustrate how to read the results. Between `b65af81f` and `0932a5dd`, the largest
group of mutually importing modules fell from 57 to 49. An edit to `world.py`
selected 127 test files, down from 134. An edit to `planet.py` selected 136, up
from 134. Removing the import of `World` broke a cycle while many callers still
depended on planetary functions. The test inventory also grew.

The graph includes type-only imports. It measures reachability. To claim a speedup,
measure elapsed time for the same workload. For an expensive cache, also count
builds and check that separate worlds and snapshots cannot share stale results.
