# RFC 0024 — Observing the accepted solve

[Decision](../0024-edge-river-channels.md) · [Startup study](diagnosis.md) ·
[Observation checks](#observation-checks)

An outer **call** advances the planet once. The temperature loop
can try several lake solves from the same opening water. The
**accepted solve** is the one whose result the loop returns. A
**posting** is a debit or credit, whether or not the water could
physically follow the route.

### What a lake gauge misses

**Follow 100 m³ of rain.** A river crosses a dry lake bed and
continues downhill to the sea. In this example 60% of the rain
goes underground and reaches the coast. Assume no evaporation or
change in river storage. What would a lake gauge tell us?

| Where we look | What we find | Water reaching the sea |
|---|---|---:|
| Groundwater | Water travels underground to the coast | 60 m³ |
| River | A surface channel carries the rest across the basin floor | 40 m³ |
| Lake | Nothing enters storage or spills over the rim | 0 m³ |
| **Total** | **The lake gauge never moves** | **100 m³** |

The startup study follows both deliveries. If a ridge crosses the
channel, the log might still show 40 m³ reaching the sea. Study A
asks whether water could cross it. Study B asks when it arrived.

For each drop, reconcile the accepted solve and follow each significant
pool’s water to the next account. A handoff to a neighboring lake
changes the first pool without reducing total lake storage. A transfer
to a glacier leaves the lake system even if the lake solver never
sees it. Keep these [accounting boundaries](#reconciling-the-lake-log)
separate.

Measure what the solver booked. A lake can send 1,000 m³ over a
storage limit even when 900 m³ would have spilled over its natural
rim anyway. Only the difference could be attributed to that limit.
The [startup study](diagnosis.md#matching-a-drop) reports transfers
and tests proposed explanations. It cannot assign causal shares
from counter totals.

### First read the existing records

Use a standalone debug command in a dedicated process. Set
`MANTLE_BLOOM_LAKE_LINEAGE_TRACE=1`. Read the resulting
`world.hydrology_cache.lake_water_ledger` and
`lake_solve_trace.transfers`. Keep stable surface keys and the
ordered transfers. A source node can be the outlet of a pooled body.
It need not identify the cells that supplied the water.

The cached ledger includes phase adjustments and later routing
changes. Its ocean total cannot stand in for the original lake
export. The existing trace omits some displacements, holds and
ordering information. Record exactly which [questions](diagnosis.md#matching-a-drop)
can be answered and what remains unknown.

### Observe only missing boundaries

Wrap the names used by the Python callers, then restore them on
exit. Keep the same application build and inputs. Copy values
before mutation. Buffer each trial separately and associate its
records with the returned `solve_lakes_prognostic` object. Commit
only the exact result selected by `_solve_lakes_self_consistent_temp`.
A failed identity match invalidates the observation. Keep the other
trials’ count and overhead only.

| Boundary | What to retain |
|---|---|
| `solve_lakes_prognostic` | Opening combined column, area, masks, hierarchy, receiver map, lake and ice geometry, outlets and capacity inputs. Copy the returned ledger, depth and overflow arrays before phase rewrite. |
| `_build_solve_trace` | Read `_PrognosticAccounting` for both lake and sea cap volumes and affected body counts. Missing calls are not measured zeros. Check empty-forest paths separately. |
| `_receive_displaced_opening_water` | Depth × area before and after, owners and displacement targets. Count a move within the lake system once. |
| `_export_orphaned_storage` | Water at each newly unowned origin before export, current ocean mask, changes in overflow arrays and total and ocean-subset counters. Keep other ocean exports separate. |
| `_transfer_lake_cap` | Water-equivalent lake ice transferred to glaciers before and after the solve, with cells and any melt adjustment. Reconcile both with the cached total. |
| River routing in `compute_hydrology` | Separate the source and overflow passes from attribution-only sweeps. Track land orphan outflow from its original cell through storage, losses, settlement, ocean export and later corrections. Preserve pre/post-correction records. |
| World gather and `update_sea_level` | Surface keys, water shares, adjacency, areas, terrain, prior channels, glacier surfaces, masks, prior ocean overlap, basin labels and sea levels. Record trapped inventories, partial fills and changes in classification. |

Where a returned aggregate mixes sources, give bounds. If the path
or an intermediate writer is missing, do not fill it in from the
final map. No extra forward solve, application flag or save field
is part of this proposal.

### Reconciling the lake log

Give every observation a world, call, trial and stage. Within one
solve use its own leaf and body identities. Match across calls by
surface footprint and recorded remapping. Report the affected
volume if keys cannot be joined. Follow the [system equation](diagnosis.md#where-did-the-water-go)
before drawing conclusions from individual pools.

1. Align persisted liquid and ice with the gathered state. Record
   the first lake-ice handoff separately. The solver opens after it.
2. Reconcile the combined column, including direct exports and the
   unordered remainder when lineage is incomplete. A tier count
   labels spill, even if another lake receives it. It adds no water.
3. Reconcile phase partition, snowfall, the closing handoff and
   remapping back to world storage. Compare the two handoffs with
   `glacier_transfer_m3`. Show both beside every system result.
   Avoid subtracting a handoff again from a ledger that includes it.
4. Separate the 1 m trapped-water cutoff from physical discharge.
   On 1 m² a fall from 1.01 to 0.99 m removes 1.01 m³ from the
   trapped inventory but only 0.02 m³ from storage.

### The river at reload

Show persisted depth × area and initialized river stock separately.
Where initialization supplies discharge times residence time,
record the signed adjustment and its source. Never count it as
new runoff. Keep groundwater relocation, rain on ice, glacier and
bare-snow releases and ocean bypasses distinct. Trace wet snowfall
once from the original ice-partition cell to the sink receiving
the combined precipitation supply. Report discrepant keys.

### Observation checks

- Run a fixture with several trials and distinct outputs. Selecting
  the wrong trial or adding two trials must fail. Suppress a debit
  and change a recipient without changing totals in separate tests.
  Require failure when the fields are observable. Otherwise record
  the missing field and apply the [review rule](diagnosis.md#first-decision).
- Test an empty forest, displaced storage, land and ocean orphans,
  both cap tiers, a fully glaciated root, a retained and a forwarded
  spill, and each ice handoff in isolation. Check the worked examples
  in the startup study. Retain native signed residuals, including
  defects. Reconcile measured versus reported amounts within
  10⁻⁹ × max(1 m³, opening stock, gross throughput) per account.
  Never transfer a numerical residual to an invented recipient.
- With identical trace settings require identical state, caches,
  random sequence and saves before and after reload. Compare physical
  fields with tracing on and off in fixtures. Preserve native results
  on I/O or memory failure, invalidate any partial observation and
  stop expansion. Keep captures private. Publish commands, hashes,
  build, controls, compact tables and gaps under `analysis/issue<N>/`.

### Runtime and storage

Time control, readout, wrappers, independent sums, mask comparisons
and serialization separately. Report median and range of the three
paired first-call durations, peak RAM and scratch. Reprice before
expanding. Never omit records to meet a budget.

### Schedules and cohorts

Use a dedicated detached `origin/main` control. Pin the SHA and run
the original control and the wrapped build from identical starts.
Set `MANTLE_BLOOM_RIVER_ARM=off` and verify `river_substeps.ARM.mode`
is `off` so no later river march reroutes the captured water. Compare
the two live runs before interpretation. For probe parity use the same
trace setting in both arms to isolate readout overhead. Also compare
trace on and off for physical fields and random state. Strip only
documented diagnostic-only fields when comparing different trace modes.

Use seed 910211954 for the generated sample, one 10 kyr call
and one 100 kyr call from identical starts. Repeat the 100 kyr call
with the shipped 1,000-year lake setting. For this generated world
use terrain density 4, cratons first, synthetic relief,
glacier march and rift lines on, `contact_drag_multiplier=0.5` and Earth
parameters. For matched schedules override the shipped 1,000 yr lake
setting with 50 yr to isolate outer-step sensitivity. Pin `lake_step_years=50`, `lake_stop_mode="resolve"`,
`glacier_step_years=250`, `glacier_stop_mode="resolve"`,
`keep_land_off_poles=False`, `climate_density=4` and `ocean_nside=16`.
Record resolved settings after generation and load.

For the production comparison enable `slab_memory`, `slab_pull_enabled`,
`slab_couplings_enabled` and `slab_flow_enabled` with `slab_f_seed=0.20` and
`mantle_flow_multiplier=0`. Verify Stage 3 slabs initialized and the startup guard
passes. Report a missing driver as invalid.
Use `basin_fill=True`, `groundwater_share=0.6`, `lake_sediment_capture=True`
and both deposition multipliers at 1 except in named ablations. Measure the full
runoff seen by the breach screen before groundwater relocation separately from the
actual supply reaching lakes. Keep load-time settings on historical
saves. Freeze the manifest. Test the [startup pairs](diagnosis.md#startup-comparison)
separately. Publish the settings and posting discrepancies by call.
There is no validation cohort or physical coverage gate in the startup study.

### Only after a new decision

If a missing record can change a finding, present that case to the
owner. The [earlier replay design](https://github.com/adubey/mantle-bloom/blob/3d51f4dbfcc3f6d59033ecd927170e5ff8991167/rfc/0024/reporting.md#capture-and-replay)
and its [fixtures](https://github.com/adubey/mantle-bloom/blob/3d51f4dbfcc3f6d59033ecd927170e5ff8991167/rfc/0024/reporting.md#routing-fixtures)
remain available for that decision. The startup study does not authorize a
solver copy, two-pass replay or hydraulic path certification.
