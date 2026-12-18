# RFC 0024: Rivers live on edges: one framework for river channels, breach notches and lake rims

- **Status:** Draft
- **Date:** 2026-12-18
- **Tracking issue:** none yet (opened at acceptance, per the [lifecycle](README.md#lifecycle))
- **Related:** #1239 (the exploration this RFC comes from; every number below is in its comments), #1265 (flow loops, merged),
  #1264 (isolated deep nodes in rifts), #1208 and #1207 (extra lakes on the ETOPO Earth map),
  #867 (breach passages); RFCs [0016](0016-effective-land-water-store.md) (land water),
  [0015](0015-frozen-water-in-physical-units.md) (lakes and ice)

## Problem

On the ETOPO Earth map the model holds about 11 times Earth's lake area (13.98 Mkm² of lake against the 1.254 Mkm² of the 132 lakes of at least 1,000 km² used here), and most of its major rivers are more than a factor of two from Earth's.
Both come from one design fact: **a river is stored on a node, but the things that decide where water goes are
between nodes.**

**1. Lakes collect behind rims the real river has already cut.** The Earth save samples the ETOPO 2022 bed at node
points. Lake surfaces are stored as flat ground, and a node is a 64 km, about 4,100 km² sample. The lake model
overflows a basin at the lowest *pass* on its rim, where the pass between two neighbours is, by default, the higher
of their two elevations (`breaching.interface_pass_elevation` takes the higher of the two nodes' passage heights). A
river crossing from node A to node B runs in the valley floor, below both samples. The model only sees the two
sample heights, so the basin behind them fills. On merged `main` (commit `ec0399f3`), two 10,000-year steps from the
1,212-river depth-informed year-zero Earth save, the standard map has 609 land lake bodies with 13.27 Mkm² of "extra"
lake area (wet nodes outside any HydroLAKES polygon of at least 1,000 km²) beside 0.707 Mkm² of real lake area
(Earth's 132 lakes used here cover 1.254 Mkm²).

**2. The node channel cannot fix it.** A node carries `channel_depth` and `breach_notch_depth_m`, and
`channel_passage_elevation` lowers the node's passage by their sum, but never below the node's lowest neighbour.
The edge pass is still the higher of two nodes' passages, so a deep channel on A does nothing if B's passage is high.
The depth-informed save already sets node channel depth from river data, and it still has 13.27 Mkm² of extra lake
area.

**3. External per-edge cuts do fix it, which makes them a second river model.** In scratch probes outside the model
(#1239), lowering the pass on each edge a real river crosses to the valley floor, with two guards, gave:

| Metric (merged `main`, 2 × 10 kyr) | Standard | Burn only | Burn + cuts | Earth |
|---|---:|---:|---:|---:|
| Extra lake area (Mkm²) | 13.27 | 13.29 | **5.09** | 0 |
| Real lake area (Mkm²) | 0.707 | 0.786 | 0.773 | 1.254 |
| Land lake bodies | 609 | 618 | 311 | 132 |
| Land area reaching the ocean | 79.1% | 79.1% | 91.9% | – |
| Ocean export, ledger (km³/yr) | 32,022 | 31,998 | 34,947 | about 37,300 |
| Rivers within ×2 of Earth (of 26 major) | 7 | 7 | 14 | 26 |
| Median model/Earth discharge factor | 4.9 | 4.9 | 1.9 | 1 |

The burn is HydroLAKES lake depths lowered into node elevations (plateau level, 10 m tolerance). It does nothing alone
for the extra lakes and is needed only to keep the real lakes from draining. The cuts are the whole effect. But the
cuts are a second description of the same rivers: a file of per-edge pass heights beside the node channels, held in
neither the save nor the model, derived from the same river lines, and mapped to the node cloud by position at each
call. Two river models disagree: node channels steer routing and erode, cuts set rims.

**4. A node's lowest neighbour is also a wrong reference for routing.** `_compute_flow_direction` only considers
neighbours strictly lower than the node, then prefers the deepest channel among them. Of the 12,286 HydroRIVERS river
edges (reaches of at least 10,000 km² upland, mapped to nodes) applied in the first step of a probe, 25% pointed to a
node that was not lower than its start, and 75% differed from the model's own choice. That is how a real river
crosses a flat lowland sampled at 64 km. #1265 (merged) removed the flow loops this caused by sharing the
channel-preferred downhill target with the lake hierarchy. After it, 79.1% of land area reaches the ocean (standard)
and 91.9% (burn + cuts), and the Amazon mouth is still 13,800 and 18,300 m³/s against 205,600 on Earth.

**5. The cuts needed two guards that are really rules about rivers.** The first version of the cuts dried Victoria
(a cut on a river that flows past Lake Edward, outside Victoria's outlet), Great Bear (a correct sill cut below
ETOPO's flat lake level), and Great Slave (a Mackenzie valley-floor cut far downstream). They were fixed by a
**basin filter** (a cut on a lake's rim counts only if the river there drains through the lake's real outlet) and a
**lake-surface floor** (no cut below the lake's own surface). Both were tuned on three lakes.

**What the evidence does not show.** It is one save, one cloud, and two 10,000-year steps with the cuts held fixed. It
does not show that edge channels evolve sensibly in a long run, that they hold in generated (non-Earth) worlds, or that
the cuts' effect holds at 100 kyr steps (not run with the cuts). It also does not explain why several
rivers (Mackenzie 368% of Earth, Nile 371%, Yellow 630%, Yukon, Indus, Ob, Amur, Columbia) are far *above* Earth with
the cuts; the Mackenzie, Yukon, Indus, Ob and Yellow are already above Earth without them. And a gate result from
before #1265 (edge directions raised the Amazon's share reaching the ocean from 11% to 42%) has not been rerun on the
fixed code.

## Proposed solutions

**What happens in nature.** A river is a continuous line of low ground. Its water leaves a lake at the lowest point
on the lake's rim, the outlet sill, set by the river's valley floor, and moves on from cell to cell along the
channel. A lake level follows its outlet. Public river and lake datasets (HydroRIVERS
[[Lehner & Grill, 2013]](#ref-lehner2013) and HydroLAKES [[Messager et al., 2016]](#ref-messager2016), with lake
depth estimates from GLOBathy [[Khazaei et al., 2022]](#ref-khazaei2022)) record rivers as downstream-ordered lines
with explicit direction and lakes with surface elevation and a pour point. Depression filling and spilling
([[Barnes et al., 2014]](#ref-barnes2014)) is the standard way to route water out of pits; the model's lake hierarchy is
its own version of it.

**Alternative A: keep the cuts as a separate per-edge file beside the node channels (the probe, made permanent).**
Smallest change; it works. But it makes permanent two river models that disagree: a node channel eroded by the model
and a fixed edge floor that erosion never touches, and a file that must be rebuilt for every save and every cloud.

**Alternative B: burn the valley into node elevation (deepen the node's channel to the valley floor on both nodes).**
This changes the terrain: isostasy and erosion budgets move with it, and the node's height, which is a correct mean
for its 4,100 km², would be lowered to a river's valley floor. The depth-informed save already tries a version of this for node
channel depth and still has 13.27 Mkm² of extra lakes, so it does not reach the rim.

**Alternative C (recommended): the river is one record on the edge it crosses.** Each river crossing is stored on the
upstream node as its outgoing edge: the downstream neighbour, the edge's **floor** (bed height at the crossing), and
the channel depth and width. The edge pass for lake rims is the edge's floor, the direction of routing along the river
is the edge's direction, and what is now `breach_notch_depth_m` becomes the same record, made by a breach instead of
imported. Today's node `channel_depth` and `channel_width` become the reach properties of this record. The cuts stop
being a second model; they are what a river channel is.

**Recommendation and why.** C removes the disagreement between two descriptions of a river, keeps the one probe that
worked (the floor is the cut), and puts the basin filter and lake-surface floor where they belong, as rules about what
a river does at a lake. It costs more than A and needs a migration, so the plan below delivers it in rungs.

## Design

**Provisional.** Every file and constant named exists on `main` unless marked *new*.

### The edge record

Each node *i* may carry one outgoing channel edge: `channel_out_key` (the plate and cell key of the downstream neighbour,
so it survives the node cloud being rebuilt each step; -1 if none), `channel_floor_m` (bed height above sea level at the
crossing, m; a sentinel when there is no edge), and the node's existing `channel_depth` and `channel_width` (m). All are persistent surface fields in
`surface_fields.py`; `channel_out_key` is categorical (carried with its cell), the floor is intensive and fades with
uplift as `channel_depth` does today (via `channel_reference_elevation_m` and `uplift_since_reference_m`).

At each hydrology call the key is resolved to a current neighbour of *i*. If the downstream cell is no longer a
neighbour, the edge is dropped for that call and counted. In the probe, 4 of 18,737 river node pairs were not
neighbours.

### What reads it

1. **Lake rims.** `interface_pass_elevation` takes `min(max(passage_i, passage_j), channel_floor_i)` for an edge *i* to
   *j* (and the reverse for *j* to *i*). A channel edge never raises a pass. This is exactly the cut. The lake-surface
   floor and the basin filter are applied when edge channels are imported or created, not each step (below).
2. **Routing.** In `_compute_flow_direction`, a node with a channel edge to *j* sends its water to *j* when
   `channel_floor_i` is not above the node's water surface, even if *j*'s centre is not lower. This replaces the rule
   "strictly lower neighbour" for river nodes only; a node with no edge keeps today's rule. Physical reason: a node's
   elevation is one sample, and the river runs in sub-cell relief below it.
3. **Breaches.** `breach_depressions` writes its notch as a channel edge along the least-climb path
   (`channel_floor_m` = the passage minus the notch) instead of `breach_notch_depth_m`, with the same persistence and
   fade.
4. **Erosion.** The stream-power incision (`_river_erosion_amount`) lowers `channel_floor_m` along the edge, deposition
   raises it, and uplift lifts it with the node. The channel volume is taken from the upstream node's column and booked
   once in the sediment ledger (gate 2).

### Other agents that cut a channel

The record is the same whatever carved the floor, so the question is which agents write a floor and which only move
material. In the code today:
- **River incision** (stream power): the main writer, as above.
- **Glacier erosion and overflow-ice scour:** `apply_erosion` already grows `channel_depth` from "this step's river- and
  glacier-erosion terms, plus the scour of overflow-laden ice" (`OVERFLOW_ICE_SCOUR_*`), so glaciers already cut the
  same record. As edges, a glacier-cut valley floor stays after the ice retreats and lowers the lake rims it crosses.
  The ice's own routing (`ice_flow_target`) follows the ice surface, not the bed, and stays a separate graph.
- **Breach notches** (`breach_notch_depth_m`): become edge floors (Phase 1).
- **Lake outlet incision:** a lake's outlet is an ordinary edge, lowered by the river rule.
- **Landslides and mass wasting** (`SEISMIC_EROSION_*`, `MASS_WASTING_*`): lower a slope and spread debris downhill. They
  create no channel, but their debris can dam one, which is deposition on the edge floor (it raises it).
- **Wind and weathering** (`WEATHERING_COEFFICIENT`): lower the surface broadly. Wind hollows are pits, not channels.
- **Not in the model, and out of scope:** subglacial meltwater tunnels, submarine canyons, karst and groundwater
  channels, lava channels.

I have read the glacier and overflow-ice terms in the `apply_erosion` docstring; I have not traced the mass-wasting code
into `channel_depth`.

### Plate motion and tectonics

Plates carry their terrain as cells on a lattice in the plate's own frame, and every per-node field is a parallel array
that rotates with the plate (`docs/architecture.md`). The hydrology node cloud is rebuilt each step from world positions
with each node's nearest neighbours, which can lie on another plate. So:
- **Inside a plate,** an edge rotates rigidly with it. Its stored key stays valid until a cell edit removes the cell.
- **Across a plate boundary,** the two cells move apart or together. The key stores the plate and the cell, and is
  resolved each hydrology call. If the target is no longer a neighbour, the edge is dropped for that call and counted;
  routing falls back to the ordinary rule, and the edge is rebuilt if the channel persists. At a relative speed of
  5 cm/yr (an illustrative figure, not a model value) a boundary moves about 0.5 km in a 10 kyr step and 5 km in a
  100 kyr step, against 64 km node spacing, so an edge survives several steps before it slips a node.
- **Cell edits (insert, remove, refine, merge)** carry fields through each field's remap class. `channel_floor_m` is
  intensive and coarsens and merges by keeping the lowest floor, as `channel_depth` keeps the maximum so a channel is not
  averaged shut (`quad_merge`, `sparse_quad_patch`). A merged cell keeps the edge of its deepest member. An edge whose
  target is subducted, rifted away or merged away is dropped.
- **Uplift and subsidence** move the floor with the node. The existing pattern is `channel_reference_elevation_m`: erosion
  reads the rise since the last pass and wears the channel down. Floors lift with the node by the same rule.
- **New crust** (rifts, arcs, plateaus) has no edges and gets them through the creation rule. Rift nodes that appear
  isolated and deep (#1264) are a separate defect.

I have not read how cell keys are re-issued on merge or refinement, or whether nodes on opposite sides of a boundary
are in each other's nearest-neighbour set. A synthetic two-plate test (candidate gate 6) checks both.

### Import for Earth saves

At save build (`bin/debug/build_earth_save.py`), from HydroRIVERS reaches of at least 10,000 km² upland (273,674
reaches; vertices are downstream-ordered, checked against `NEXT_DOWN`), map consecutive vertices to nodes, take the
valley floor as the minimum of the nodes and the lowest sample along the crossing (as in the probe), and write the edge
record. Then apply two rules, which are the probe's two guards:
- **Basin rule:** a floor on an edge adjacent to a lake's catchment is kept only if the river there drains through the
  lake's outlet reach or lies downstream of it.
- **Lake rule:** no floor on a lake's rim edge is lower than the lake's surface (HydroLAKES `Elevation`), and the lake
  depth is burned into the node elevations (plateau level, 10 m tolerance), because the bed stores lakes as flat ground.

### Edges in generated worlds

An Earth import has real rivers to read. A generated world has none, so the edge record needs a creation rule.
Two candidate sources, which gate 4 compares:
- **(a) Spin-up:** edges appear and deepen only through the model's own processes. A node whose `channel_depth` has passed
  `CHANNEL_PREFERENCE_THRESHOLD_M` (5 m, the model's own "a real channel exists" test) gets an edge to its flow target,
  with its floor taken from the node's `channel_passage_elevation` today, and erosion then lowers the floor (`_river_erosion_amount` applied to the floor). A breach writes an edge
  directly. Nothing is added by hand.
- **(b) Deliberate cuts:** at generation, after the first routing bootstrap (`initialize_river_channels`), put an edge
  on every river node's outgoing flow and set its floor to the lowest relief in the cell (the model already carries a
  sub-cell relief per cell, `CellHypsometry`, for partial-cell flooding), the generated-world analogue of the ETOPO
  valley-floor lookup. This is "thoughtfully adding cuts" in the sense of the Earth import.

### MVS and fallback ladder

- **Phase 1 (MVS):** the edge record and the rim rule (a floor only ever lowers a pass); the Earth import; edge
  creation (a) and (b) for generated worlds; the floor lowered by the existing stream-power incision and raised by
  deposition and uplift (so the four gates can be run); breaches write edges. Node `channel_depth`/`channel_width` stay
  as the reach properties and `breach_notch_depth_m` is retired only if gate 2 passes.
- **Phase 2:** the routing rule for river edges (a node with an edge sends water to its target when the floor is not
  above the node's water surface), if the post-#1265 measurement M1 below shows it still helps.
- **Refinement targets (follow-up issues):** Earth discharge matching, the rivers that run above Earth (M2), and held-out
  lake retention (M3).
- **Fallback ladder:** if gate 2 fails, floors are held fixed (never eroded) and the RFC stops at an Earth-only import,
  which is Alternative A with a saved file; if gate 4 fails for (a) and passes for (b), keep (b) only; if it fails for
  both, the rim rule is not sufficient for generated worlds and the RFC is revised or withdrawn. Falling back a rung is
  pre-authorised.

### Gates

Each gate that steps the simulation is scored at 10 kyr and 100 kyr steps over the same total age, has an
iteration budget of 3, and is scored on a development cohort kept apart from the held-out seeds. Thresholds marked
*proposed* are open for review.

1. **Can the water budget be closed with edge channels?** The land-water ledger closes (`residual_m3` at its existing
   tolerance, per step and cumulatively), the river-water ledger closes, and cycle settlement and land-sink settlement
   stay at 0, on the Earth save (2 × 10 kyr and 100 kyr) and on the development worlds. Water on an edge channel
   has one owner: the river reservoir of the upstream node.
2. **Does erosion work with river-cuts?** Over a run, floors deepen where discharge and slope say they should, never rise
   above the passages of their own two nodes without deposition, and the eroded channel volume is booked once in the
   sediment ledger (volume of the incised channel, width × length × lowering of the edge, taken from the upstream
   node's column). *Proposed:* sediment-ledger residual under 1% of eroded volume per step; no new flow loops; no edge
   floor below the ocean-floor reference; runtime within 10% of control.
3. **Are there fewer spurious lakes with river-cuts, on 5–10 random worlds?** Seven generated worlds from the
   development cohort (10 if time allows), each stepped to 1 Myr (100 steps of 10 kyr, and 10 steps of 100 kyr) with and without edge channels, from the same
   save. A generated world has no ground truth for "spurious", so the metric is a stated proxy, the same one the
   Earth probe used: lake bodies not touching a real lake there, which here becomes **bodies of 1–2 nodes and bodies of
   more than 10 nodes**, counted by number and by area, as lake area per land area. *Proposed:* lower in at least 80% of
   worlds and by at least 25% at the median.
4. **Substantially fewer spurious lakes if (a) the simulation runs a while, or (b) cuts are added thoughtfully, as in the
   ETOPO map?** The same worlds and metric, for (a) spin-up of 100 climate steps at 10 kyr per tectonic step (1 Myr; the 10-step, 100 kyr run is the second step size; the cost per world is to be measured in the first run) and (b) deliberate cuts at generation. *Proposed:* "substantially" is a
   median reduction of at least 50% against the no-edge control at equal age, which is what the cuts did to extra lake
   area on the Earth map (13.27 to 5.09 Mkm², a 62% fall). The gate passes if (a) or (b) does. Which one passes
   decides which creation rule ships.

### Candidate additional gates (for reviewers to critique)

The four gates test the water budget, erosion, and lakes. Three things they do not test:
5. **The real lakes and rivers are not harmed.** On the Earth save the burn and cuts must not dry a real lake or push a
   river farther from Earth than the standard map: real lake area at least 0.70 Mkm², no named guard lake (Victoria,
   Tanganyika, Great Bear, Great Slave, Erie, Michigan, Huron, Superior, Ontario, Baikal) loses more than 20% of its wet
   nodes, and no major river's discharge ratio to Earth worsens by more than a factor of 1.5 against the standard map.
   A pass that merely drains lakes would satisfy gates 3 and 4; this gate catches it.
6. **Edges survive plate motion.** On a synthetic two-plate world and on three development worlds over 1 Myr, the share of
   edges resolved after each step is above a threshold (proposed: 90% inside plates, 70% across a boundary) and no flow
   loop or land sink appears at a plate boundary that the control does not have.
7. **Step-size robustness.** The gate results at 10 kyr and 100 kyr over the same age agree within a stated factor
   (proposed: spurious lake area within 25%, ocean export within 5%).

### Measurements before implementation (not gates)

- **M1: does the direction rule still help after #1265?** Rerun the edge-direction probe on merged `main` (Amazon share
  reaching the ocean, mouth discharge, loops). If the Amazon mouth moves under 10% and no loops form, Phase 2 is not needed.
- **M2: why do some rivers run far above Earth?** Attribute the Mackenzie, Nile, Yellow, Yukon, Indus and Ob overshoot
  (glacier melt, lake overflow into rivers, or the rain field), one controlled change each.
- **M3: held-out lakes.** The two guards were tuned on Victoria, Great Bear and Great Slave. Score retention of the
  other lakes once.

### Cost, compatibility and knobs

- **Runtime:** the rim and routing rules read two new per-node arrays; no search. The probe's per-call nearest-node map
  (one k-d tree query for each reach vertex, about 1.5 million vertices) is replaced by key lookups for river nodes
  only.
- **Save compatibility:** new surface fields with defaults (`channel_out_key` -1, `channel_floor_m` at its sentinel), so old saves load unchanged and
  have no edge channels. Phase 3 retires `breach_notch_depth_m`: the retired field needs an `npz_save._RETIRED_FIELDS`
  entry and a test that loads a real pre-change save.
- **Open design question:** a channel edge has no area, so the incised channel's volume needs one owner. The text
  proposes the upstream node's column; gate 2 tests it.
- **Knobs.** Minimum upland of an imported river: 10,000 km² (design choice; sensitivity at 5,000 and 20,000). Burn
  tolerance: 10 m (design choice; 50 m dug Victoria's rim node). Basin rule and lake rule radii (20 km to the river,
  30 km to the outlet): design choices tuned on three lakes; held-out check in G3. No knob has a literature value.

## Detailed design (provisional touchpoints)

- `backend/app/surface_fields.py`: two new fields next to `channel_depth`; later retire `breach_notch_depth_m`.
- `backend/app/hydroclimate/breaching.py`: `interface_pass_elevation` (takes the floor), `channel_passage_elevation`,
  `breach_depressions` (writes edges in Phase 3).
- `backend/app/hydroclimate/hydrology.py`: `compute_hydrology` (where the pass is assembled), `_lake_interface_pass`.
- `backend/app/hydroclimate/hydrology_routing.py`: `_compute_flow_direction`, `_downhill_flow_target` (shared with the
  lake hierarchy since #1265, so the routing rule must be shared there too).
- `backend/app/hydroclimate/lakes.py`: `build_lake_hierarchy` already takes the per-edge pass and `downhill_target`.
- `backend/app/hydroclimate/erosion.py`: `_river_erosion_amount`, the channel-depth growth and fade (Phase 3).
- `backend/app/initial_terrain.py`: `initialize_river_channels` (seeds node channels; Phase 3 seeds edges).
- `bin/debug/build_earth_save.py`: lake depth burn and the edge import.
- Tests: `test_breaching.py`, `test_hydrology_routing.py`, `test_initial_terrain.py`, a new edge-channel test with a
  minimal pit-with-an-uphill-river graph, and a node-cloud-rebuild test.
- Docs: the hydrology page under `docs/simulation-model/`.
- New: an `analysis/issue1239/` reproduction of the probe (HydroRIVERS and HydroLAKES are public downloads and are
  read by scripts, not checked in).

## Assumptions and uncertainty

- The ETOPO bed is the truth for node heights; the edge floor is the only source of sub-cell relief. The floor comes
  from the same elevation grid, so it is as good as that grid.
- HydroRIVERS and HydroLAKES are modelled products. Earth discharge here is HydroRIVERS `DIS_AV_CMS`, itself a model, not a gauge.
- The two guards were tuned on Victoria, Great Bear and Great Slave. Lake Malawi stays dry for an unrelated reason (a
  4 km deep isolated node in the rift; #1264) and is a dependency for the lake picture, not for this RFC.
- **No generated-world evidence yet.** Everything above is from one Earth save. Gates 3 and 4 are the first test on
  generated worlds, and the metric for "spurious" there is a proxy.
- The probe held the cuts fixed for two 10,000-year steps. Nothing shows how an eroding or deposited edge floor
  behaves; that is what Phase 3 and G4 are for.
- Ocean export in the table is the model ledger; the Earth value (about 37,300 km³/yr) is from a search summary of
  Dai and Trenberth that the author has not read, so it is a rough check only. It is not cited.

## Acceptance criteria

Phase 1 (MVS), with the four gates first:

- [ ] Gate 1: the water budget closes with edge channels (Earth save and development worlds).
- [ ] Gate 2: erosion works with edge floors (the checks above).
- [ ] Gate 3: fewer spurious lakes on 5–10 random worlds at 1 Myr (proposed: 80% of worlds, 25% at the median).
- [ ] Gate 4: substantially fewer with (a) spin-up (100 climate steps of 10 kyr) or (b) deliberate cuts (proposed: 50% at the median).
- [ ] Candidate gates 5–7 (the real lakes and rivers are not harmed, edges survive plate motion, step-size robustness) if adopted.
- [ ] On the Earth save, steps of 10 kyr and 100 kyr (2 steps each as in the probe, and 1 Myr on one run): extra lake area at most 6 Mkm² (standard 13.27), real lake area at
      least 0.70 Mkm², flow loops 0, ocean export at least 34,000 km³/yr, at least 14 of 26 major rivers within
      ×2 of Earth (probe: 14; standard: 7), and no river worse than the probe's.
- [ ] Runtime within 10% of control; save size growth under 1%.
- [ ] A save from before the change loads with the original behaviour (the new fields default to "none"); if
      `breach_notch_depth_m` is retired, a real old save loads.
- [ ] Unit tests: the rim rule, the cloud-rebuild resolution of an edge key, floor erosion and deposition, ledger
      closure on a minimal pit-with-an-uphill-river graph.

## Falsification criteria

- If gate 3 fails on most worlds (edge channels do not reduce spurious lakes outside the Earth map), the Earth result came
  from the ETOPO sampling and not from the edge framework; keep the cuts as an Earth-save file (Alternative A) and
  withdraw the generated-world part.
- If gate 4 fails for both (a) and (b), generated worlds do not get the lakes' relief from the sub-cell model, and the
  edge floor's source needs a different design; revise before implementing.
- If gate 2 fails (floors cannot erode without breaking the ledger or creating loops), edges stay static, which is
  Alternative A.
- If Phase 1 on the Earth save cannot get extra lake area below 8 Mkm² although the probe did, the edge record is not
  equivalent to the cuts; reject Alternative C.
- If the direction rule (Phase 2) creates loops or lowers the share of land reaching the ocean, drop it.

## References

- <a id="ref-lehner2013"></a>Lehner, B., & Grill, G. (2013). Global river hydrography and network routing: baseline data and new approaches to study the world's large river systems. *Hydrological Processes*, 27(15), 2171–2186. https://doi.org/10.1002/hyp.9740
- <a id="ref-messager2016"></a>Messager, M. L., Lehner, B., Grill, G., Nedeva, I., & Schmitt, O. (2016). Estimating the volume and age of water stored in global lakes using a geo-statistical approach. *Nature Communications*, 7, 13603. https://doi.org/10.1038/ncomms13603
- <a id="ref-khazaei2022"></a>Khazaei, B., Read, L. K., Casali, M., Sampson, K. M., & Yates, D. N. (2022). GLOBathy, the global lakes bathymetry dataset. *Scientific Data*, 9, 36. https://doi.org/10.1038/s41597-022-01132-9
- <a id="ref-barnes2014"></a>Barnes, R., Lehman, C., & Mulla, D. (2014). Priority-flood: An optimal depression-filling and watershed-labeling algorithm for digital elevation models. *Computers & Geosciences*, 62, 117–127. https://doi.org/10.1016/j.cageo.2013.04.024
