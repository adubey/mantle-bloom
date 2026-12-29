# RFC 0026: Craton strength, inventory and formation

- **Status:** Draft
- **Date:** 2026-12-29
- **Related:** [#1312](https://github.com/adubey/mantle-bloom/issues/1312) (fault relief),
  [#1003](https://github.com/adubey/mantle-bloom/issues/1003) (keel and crust),
  [#413](https://github.com/adubey/mantle-bloom/issues/413) (erosion loss),
  [#348](https://github.com/adubey/mantle-bloom/issues/348) (relief at craton edges),
  [#331](https://github.com/adubey/mantle-bloom/issues/331) (terrane docking),
  [#493](https://github.com/adubey/mantle-bloom/issues/493) (formation gate); this RFC
  replaces those six issues. RFCs [0001](0001-merge-cap-craton-loss.md),
  [0008](0008-craton-collision-jamming.md), [0009](0009-craton-mosaic.md) and the withdrawn
  [0002](abandoned/0002-craton-trench-attrition.md).

## Problem

Craton in the model is one per-node field, `craton_crust_m`: the cratonic share of a
column's crust. That one number is at once the crust's provenance, its mechanical strength
and the inventory that is calibrated against Earth. Six open issues are about what follows
from that. They share the field but are not one fault, and only some of them are a craton
being too weak.

| Issue | What is wrong | Kind | Status of the evidence |
|---|---|---|---|
| #1312 | Fault relief takes crust from cratonic donors without resistance and without carrying the craton | Too weak (a bug) | Read from the code; size unmeasured |
| #1003 | Removing a keel also removes the crust's provenance and date | Conflated state | Read from the code |
| #331 | A docking terrane is stacked rather than added as area; a cratonic one jams and never docks | Geometry | Read from the code; frequency unknown |
| #413 | Erosion removes 10–21% of the craton per Gyr | Possibly not a fault | Old baseline; see below |
| #348 | Relief at craton edges facing convergence did not rise | Unknown | Stale: predates current plate forces |
| #493 | A timer, not a quiet history, decides where craton forms | Formation | Partly superseded by #1001 |

### Fault relief (#1312)

`faults._apply_plate_fault_relief` moves Hc and `continental_material_m` from donor cells to
receivers through `relief_transfer`. It neither reads nor writes `craton_crust_m`. A
cratonic donor therefore gives crust as readily as any other, and is left with more craton
than column. The `PhaseAudit` around `faults.update_faults` clips the excess and books it
to `collision_reworked_m3`, though no collision is involved. Strike-slip shear is not
affected: it already conserves craton (#299).

The share of this account that faults write is not known. On seed 7 at `7045869b`
(0–50 Myr, 5 Myr steps), all `collision_reworked_m3` writers together took 4.4 M km³ of
3,824 M km³ (figures from #1312, kept as context: G0 sets a new baseline on its own seeds).

### Keel and crust (#1003)

A plume head strips craton within 350 km of its centre by zeroing `craton_crust_m`. Hc is
kept, but the column also loses its formation date, and its crust leaves the craton ledger
for the `decratonized_m3` sink. [Design principle 7](../docs/design-principles.md) says to
keep crust and keel apart.

### Docking (#331)

Cells dragged in behind their own plate's slab (`ctx.terrane`) are removed from their plate
and their column is placed on existing cells, so the continent thickens instead of gaining
area. A cratonic cell never gets that far: `cratons.retreat_allowed` removes it from the
retreating set in `quad_tectonics._retreat` and `collision_polarity`, so it jams at the
front. A cratonic terrane therefore neither docks nor spreads thin; it stays on its carrier
until a merge. The issue says #321 carries a terrane's craton with its crust. PR #333,
which proposed continental terrane docking, was closed unmerged, and the docking that
landed (#590, #598) is for plateau and arc crust.

### Erosion (#413)

A formed or seeded craton's whole Hc is cratonic, so every metre of bedrock erosion is
booked as craton loss. Erosion already resists by 75% at full strength.

The figures in #413 are volume shares per Gyr on `2562f63`. A volume share is hard to
compare with geology, so this RFC converts to a denudation rate. On the
[#1001 runs](../analysis/issue1001/README.md) (formation off, 0–500 Myr, 1 Myr steps,
branch commit `d2985549`), erosion took 54% and 39% of 305 and 232 M km³ destroyed. Over
roughly 101 M km² of craton that is about 3.3 and 1.8 m/Myr. This is an estimate: the area
is read from the run's continental share, not logged with the erosion. Southern Finland's
cratonic basement has averaged under 2.5 m/Myr since 1.5 Ga
[[Hall et al., 2021]](#ref-hall2020). Outcrop rates from all settings, over 10³–10⁶ years,
have a median of 5.4 and a mean of 12 m/Myr
[[Portenga & Bierman, 2011]](#ref-portenga2011). So the current rate may be plausible, and
#413's older figures may not describe current main. Gate G1 settles it.

### Relief at craton edges (#348)

#340 asked that relief within 300 km of craton edges facing convergent fronts rise against
`main`. It fell 2.5% on the one seed without merges (`6dbe92a` against `6b4e102`). The
metric counts only non-cratonic cells, while on that branch orogens ponded on top of
cratons. Orogenic flow resists entering a craton, but suture placement and underthrusting
(`_place_suture_crust`, `crust_transfer._underthrust`) do not. Since then the plate forces, rifting and boundaries have all changed (RFCs 0018
and 0023), and the branch it was measured on is now `main`.

### Formation (#493)

The formation gate asks for genuine continental crust, Hc ≤ 50 km, 500 km inside the plate,
not a belt, for 200 Myr. It does not look at strain. In the RFC 0012 G2 pilot traces, 425–1,499
of 12,944–17,158 plate-step samples changed Hc or Hm by strain while the quiet mask applied.
The traces could not follow one column through time.

The issue's main finding, that the timer controls formed volume, predates the formation
budget of #1001: formation is now capped at 1% of genuine continental area per Gyr, so the
timer decides which hosts qualify rather than how much forms. What remains is whether the
hosts that win the budget were quiet.

## Proposed solutions

### What happens in nature

Cratons are old lithosphere with thick, melt-depleted mantle roots whose chemical buoyancy
offsets their cold, dense thermal state [[Jordan, 1978]](#ref-jordan1978),
[[Pearson et al., 2021]](#ref-pearson2021). In convection models a high yield stress for
the whole cratonic lithosphere is an effective source of longevity, and weaker mobile belts
around a craton reduce how strong it needs to be
[[Lenardic et al., 2003]](#ref-lenardic2003). Deformation goes around strong blocks: lower
crust flows around the Sichuan and Tarim basins and piles up behind them
[[Clark & Royden, 2000]](#ref-clark2000).

A keel can be lost while crust remains. The eastern North China craton was destroyed
[[Zhu et al., 2012]](#ref-zhu2012), and models of rift-driven keel removal predict uplift
and denudation of craton crust that stays in place
[[Gernon et al., 2024]](#ref-gernon2024).

Terranes reach a continent as thin slices added to the accretionary wedge or underplated,
and in some terrane–continent collisions as blocks 25–40 km thick
[[Tetreault & Buiter, 2014]](#ref-tetreault2014).

### Alternatives

**A. Fix each issue separately.** Each change is small. But #1003 changes what "craton"
means to every writer, so a fault fix or a docking fix written first has to be rewritten.

**B. One strength multiplier, raised.** Raise the resistance constants until less craton is
lost. This hides #1312 and #331, which bypass resistance altogether, and does nothing for
provenance or formation.

**C. Separate keel from crust, make every writer follow one contract, and gate the rest on
measurement.** More work at the start. It fixes the two state problems once and keeps the
three uncertain questions from being decided by assumption.

**D. A full keel thickness with its own thermal and compositional evolution.** The most
physical, but it needs depletion and root growth that the model lacks, and no issue here
requires it.

### Recommendation

C. It gives the model the separation principle 7 asks for at the cost of one field.

## Design

### The craton contract

1. **Cratonic crust** (`craton_crust_m`, C, m) is provenance: how much of the column is
   cratonic. It changes by formation, or by a process that moves or consumes crust.
2. **Keeled crust** (new, `keeled_craton_m`, K, m) is protection: the part of C that still
   has a root, with 0 ≤ K ≤ C ≤ Hc. It is a thickness like C, so area-weighted remaps,
   coarsening and merges conserve it, and a mixed cell is not diluted twice. A 40 km keeled
   craton mixed with an equal area of ordinary crust gives K = 20 km.
3. **Mechanics read K; provenance reads C.** Strength is s = clip(K / 25 km, 0, 1). The
   mechanical readers are erosion, both hydrology sites (glacier march and depression
   breaching), rifting and stretch donation, `rift_damage`, `rift_strength`, shortening,
   orogenic flow, melt and delamination, retreat and attrition, the collision brake, keel
   buoyancy, `collision_polarity._pair_contacts` (jamming), fault relief, belt marking,
   and the formation queue's distance to existing craton.
4. **Each share of C and K that leaves a column has one destination** (table below). K
   follows the lithosphere: whatever moves a column bodily carries it, and crust moved over
   the mantle leaves the root behind.
5. **Writers book gross movement.** A writer that takes t of a column's Hc takes the
   cratonic and keeled shares of what leaves, computed from the column before anything
   arrives. Net thinning is not enough: a cell that exports 1 km of cratonic crust and
   receives 1 km of ordinary crust has lost label with no change in Hc. The phase audits
   stay as a check, and what they clip should be near zero.

| Writer | C leaving the column | K leaving the column |
|---|---|---|
| Fault relief (new, Phase 1) | C t/Hc, arrives on the receivers with its date; no sink | K t/Hc, keel `removed` |
| Suture thrust, underthrust, overrider handover (`_accrete_onto_survivors`, `crust_transfer`) | As today: `collision_reworked_m3` or `subducted_m3`; receivers get none | `removed` |
| Rift stretch, divergent-boundary thinning, failed rifts, rift-line flank thinning | As today: the donor thins into the existing sink; new and receiving cells get none | Thins in the same ratio, `removed` |
| Orogenic flow and melt relaminated out of the column (drawing only from Hc − K) | (C − K) t/(Hc − K), `keelless_reworked_m3` (new); receivers get none | None |
| Delamination, including shed roots (`_place_suture_crust`, `_book_shed_roots`, `_place_on_overrider`) | (C − K) t/(Hc − K), the existing `delaminated_m3` | None |
| Merge stacking overflow (`_place_stacking_overflow`) | As today, carried with the overflow | K above the capped Hc, keel `merge_capped_m3` |
| Relocation of a consumed front (`_relocate_consumed_front`) | As today, carried | None: the retreat veto keeps keeled cells out |
| Erosion | As today, net of same-step deposition (an exception to rule 5; see G1) | The amount K = min(K, C) takes, `removed` |
| Attrition (margin wear, K > 0 cells only) | As today | K × loss / C, `removed` |
| Trench retreat and subduction | As today, `subducted_m3` | `removed` |
| Strike-slip shear, spatial remaps, merges, cell handover | Carried | Carried |

Attrition takes K in proportion, not by K = min(K, C): otherwise a cell with 1 km of keel
under 35 km of craton would have to lose 34 km before it could retreat. For melt, t is only
the thickness that leaves the column; melt that stays in it changes no label. Anatexis,
orogenic relaxation, root shedding and delamination capacity read K where they read C
today, including which receivers refuse melt, so a column with K = 0 exports its continental
material along with its crust.

A column with K = 0 and C > 0 jams, resists and buoys exactly as an ordinary continental
column with the same Hc and Hm. It still jams where ordinary buoyant crust would.

Partial strength keeps today's meaning. Any K > 0 blocks retreat, as any craton does now.
Orogenic flow, melt and delamination take only Hc − K, drawing ordinary and unkeeled
cratonic crust in proportion.

### Phase 1 (MVS): fault conservation (#1312)

This is solution 5 of RFC 0002, with the receivers' demand and the refused slip added. A
strong block does not remove convergence; weaker crust around it takes more
[[Clark & Royden, 2000]](#ref-clark2000). So what a craton refuses, the ordinary donors on the
same fault give. That evidence is at the scale of whole collisions, so applying it to one
fault is a design choice.

Each `relief_transfer` call (one fault, one crust type) first finds what would move with no
craton, from the **unresisted** volumes: λ = min(1, requested credit / requested debit), and
the target rate T = λ × requested debit rate (m³/Myr). λ and T do not change with the craton
or with the step length.

- **A keeled donor** (K > 0) keeps a constant keeled share ρ_K = K / Hc while it gives, so
  with r its unresisted debit rate (m/Myr) its thickness follows dHc/dt = −λ r (1 − s), with
  s = ρ_K Hc / H*, H* = 25 km, a = ρ_K / H*. If a Hc₀ ≥ 1 it gives nothing. Otherwise its
  debit over time t is

      debit = (1 − a Hc₀) · expm1(a λ u) / a

  where u = min(r t, Hc₀ − minimum crust) is the unresisted debit already held to the floor,
  as λ uses. So a λ u < 1 however long the step, and no donor gives more than the receivers
  asked for.
- **Ordinary donors** (K = 0) together give T t less what the keeled donors gave, in volume,
  shared in proportion to their requests. Slightly keeled donors do not make up slip.
- **If there is no ordinary donor**, less moves: the receivers get only what the keeled
  donors gave.

The receivers share the actual debit in proportion to their requests. With no cratonic donor
this is what the kernel does today. Because the keeled debit has a closed form and T is
constant, the ordinary total is exact too: the result does not depend on how the step is
divided, except where a receiver reaches its thickness cap or a donor its floor. A donor at
its floor gives no more, and that volume is not passed on, as today.

Scale check: a keeled donor (Hc = 35 km, K = 12.5 km) and an ordinary one of equal area, each
asked for r = 2,000 m/Myr, over t = 10 Myr, with one receiver of that area asking
1,500 m/Myr. λ = 0.375; the keeled donor gives 3,958 m, the ordinary one 11,042 m instead of
7,500 m, and the receiver gets its full 15,000 m, over 1 × 10 or 10 × 1 Myr. A lone keeled
donor with r = 2,000 m/Myr and λ = 1 gives 11,575 m, against 20,000 m with no craton.

From a donor's actual debit t, the transfer takes C t/Hc and K t/Hc from its starting
column, so K ≤ C holds afterwards. Each receiver gets cratonic crust in proportion to the Hc
volume it receives, with the oldest contributor's date. C volume in equals C volume out, and
the K is booked once as keel `removed`. A receiver keeps the older of its own craton date
and those of the donors that gave it C. Anything still clipped is booked to a new `fault_clipped_m3` account. Strike-slip shear
adds K to the fields it conserves. The resisted debit, the make-up share and the carry go
into `relief_transfer_rs` itself, which already balances each crust type separately; redoing
that grouping in Python could leak continental C to oceanic cells and would cost step
time.

### Phase 1 (MVS): keel and crust (#1003)

- A plume head sets K to 0 and leaves C and `craton_formed_years`; it still resets the
  stable-time clock, as today. It acts
  only on cells with K > 0, so a second hit books nothing. `decratonized_area_m2` records the area.
  `decratonized_m3` stops being written; it stays so old saves balance.
- Formation requires K = 0. It sets C and K to Hc, books Hc − C to `formed_m3`, and keeps
  an older date. Re-formation on stripped crust under the same clock and budget leaves the
  #1001 calibration unchanged.
- A keel ledger balances beside the crust ledger, in m³: initial + formed − every sink =
  live K. The sinks are `decratonized`, `removed` (instrumented writers), `merge_capped`,
  `audit_clipped`, `fault_clipped` and a signed `unattributed`, so a writer that forgets K
  shows up in the last three and cannot hide inside `removed`. The same phase audits
  bracket it as C. Volume is used because it stays additive when cells overlap; keeled area (cells
  with K > 0) is a diagnostic, not a balance.
- Hm is unchanged. The model's cratonic keel is already a buoyancy term (RFC 0008), which
  now reads K.
- Overlays, stats and `cratons.diagnostics` report keeled and cratonic area separately.

**Following the stripped crust.** C − K cannot show what becomes of it: fault imports and
other unprotected crust are in it too. A measurement branch of Phase 1, not merged, adds a
diagnostic tag per cohort, set to the K that plume heads strip in 100–150, 200–250 and
300–350 Myr of the gate runs. Every site that moves or consumes C treats a tag like the
unkeeled part of C, fault relief carries it, and re-formation moves it to "rekeeled". Each
cohort closes as stripped = live + rekeeled + losses by writer, and is read 100 Myr after
its window ends (250, 350 and 450 Myr), so late strips are never judged early.

Fallback: if, pooled over cohorts and seeds, less than 25% of the stripped volume is still
live or rekeeled, **and** flow, melt and delamination account for more than half of the
loss, keep C as the floor for those three, while K still governs jamming, rifting, erosion
and faults. If other writers cause the loss, this floor would not help; revise instead.

### Phase 2: terranes added as area (#331), after gate G4

A **terrane** here is a connected patch of continental crust with ocean floor between it and
any other continental crust, and no larger than 3 M km² (a design choice, to keep
microcontinents apart from continents, whose collisions stay with RFC 0008's jamming and the
merge rules). If it meets two continental overriders, the one with the longer contact takes
it, then the lower plate id.

The candidate is to hand over the whole terrane when its front meets a continental
overrider. It runs in the topology pass after all plates have deformed, using the same
fusion as `_accrete_stranded_terrane`, so no plate's cells change during the deform pass
and collision evidence is handed on as for a merge. Columns, C, K, dates and mantle
lithosphere go with the cells. This includes cratonic terranes, which today jam.

Trench retreat runs before the topology pass and can consume an unkeeled leading edge. So
the component is selected in the collision-polarity prepass, after every plate has moved and
before any deforms, and its cells are reserved: no retreat, attrition or suture donation
takes them in that step. Tests cover a jam lasting several steps and a leading edge that is
partly keeled, each at two step sizes.

Fallback ladder:

1. Hand over the component (above). Passes if volumes close exactly and the overrider's
   area grows by the terrane's uncovered area within 20%, pooled (the remap activates whole
   cells at half coverage).
2. Keep stacking, for non-cratonic terranes only; cratonic ones keep jamming. Passes if
   nothing changes for them.
3. Leave the behaviour and record why in this RFC.

### Gated: erosion (#413), relief (#348), formation (#493)

No model change is chosen until its gate.

- **Erosion.** The `eroded_m3` ledger is a net figure: removal and deposition are applied
  together, so rock stripped and re-covered in one step books nothing. G1 therefore
  measures gross bedrock removal (after mobile cover) on keeled cells, by source, against
  rooted area-time, and reports the net ledger loss beside it. Rates are reported over
  emergent keeled area and over all keeled area; submerged shelf would dilute the second, so
  the **emergent gross rate** decides.
- **Relief.** #340's "rise against `main`" no longer has a meaning. The proposed
  replacement is absolute. Relief is max(elevation − sea level, 0) on continental cells,
  and the edge and front masks are those of `bin/debug/split_craton_rework.py`, with
  craton meaning K > 0. Within 300 km of a convergent-facing craton edge, (a) mean relief
  on the non-cratonic side exceeds that near convergent fronts with no craton within
  600 km, and (b) the cratonic side stands lower than the non-cratonic side. **This changes
  an agreed target and needs the owner's approval; merging this RFC gives it.**
- **Formation.** If G3 finds deforming hosts often win the budget, keep a strain memory D
  per column: thickness change from strain only (not erosion or magmatism), accumulated as
  |Δ ln Hc| with a 200 Myr decay, integrated exactly for a constant rate within a step and
  reset with the clock. It is an intensive field, fed by boundary strain, suture accretion,
  orogenic flow, fault relief and every kind of rift thinning. A column above the threshold
  does not qualify.

### Diagnosis gates

One new script, `bin/debug/measure_craton_rfc0026.py`, records all six. G0 runs on
`origin/main` before Phase 1; G1–G5 run after Phase 1 merges. Development seeds:
326494039, 111065103, 748935664 and 580014012 (#1001 and #493). Held-out worlds are not
used in any gate. Runs are 500 Myr at 1 Myr steps, repeated at 0.5 Myr, with rift lines,
slab pull, slab flow and glacier march on, as for new worlds, and the flags recorded.
Iteration budget: 3 per gate.

| Gate | Measures | Decision (thresholds are design choices) |
|---|---|---|
| G0 faults | C volume the fault audit clips, per Gyr | Phase 1 proceeds at any size; the figure sets the expected change |
| G1 erosion | Gross bedrock removal on keeled cells, m/Myr: mean, median, 90th percentile, by source | Mean ≤ 5: plausible, no change. Above 5: propose a fix |
| G2 relief | The two relief quantities above | Both hold: close as a metric problem. Either fails: test craton resistance in suture placement and underthrust, `CRATON_FLOW_RESISTANCE`, and `CASCADE_CRATON_YIELD_GAIN`, one at a time |
| G3 formation | Share of formed area whose host had D above 10%, following columns through remaps; eligible and formed area | Above 25%: add the strain memory. No formation on a seed: inconclusive |
| G4 docking | Distinct terranes that meet a continental overrider, before the craton veto and before retreat (cratonic and not), with the size distribution of all such patches, including those over the 3 M km² limit: each component's area counted once; repeated exposures and area actually transferred reported separately | At least 1% of genuine continental area per Gyr: build ladder step 1. Less, or no events: leave it |
| G5 craton against craton | Distinct contacts jammed with K > 0 on both sides: count, length, time until merge, and convergence during the jam, per Gyr | No change in this RFC. The figures go to the owner; a proposed design would be a separate RFC |

A terrane is counted at its first encounter and its cells are tagged; a later component
holding tagged cells is not counted again, however many steps it stays jammed.

G2 uses three masks, with cratonic meaning K > 0: the non-cratonic side of a
convergent-facing craton edge (`_edge_window` and `_convergent_front`); the cratonic cells
within 300 km of that side; and, as control, non-cratonic continental cells within 300 km of
a convergent front and more than 600 km from any cratonic cell. Means are area-weighted over
snapshots every 10 Myr from 100 to 500 Myr, pooled across seeds, with each seed reported.

G2 also reports shortening and placed volume at matched front types and convergence rates,
since relief includes inherited topography and erosion. An empty window on a seed, or the two
step sizes disagreeing on either inequality, makes G2 inconclusive. One passing inequality
does not excuse the other. G3 reports D beside clock resets and shear and Hm histories:
shear that preserves thickness gives D = 0 even on an active host, so D cannot clear one.

The brake multiplier is not a G2 lever: the brake takes the weaker side's strength, which
is zero against ordinary crust, and its factor is already clipped to 1 at full strength.

### Cost, saves and knobs

One float per node; no new per-step search. The fault change adds a few array operations
per active fault. Terrane handover is per front and rare. Phase 1 must stay within 2% of
baseline step time.

Old saves: a missing node field is filled with its default, which would leave every craton
without a keel. The backfill in `persistence.py` is keyed on the **world** lacking a keel
ledger, not on a plate lacking the field (unmaterialised default fields are omitted, so a
stripped plate could be re-keeled). It sets `keeled_craton_m` to `craton_crust_m` and opens
the ledger from it. Columns stripped before this change stay ordinary.

New worlds set K with C where C is set, in `cratons.seed_cores` and
`cratons.seed_initial_cratons`, and `synthetic_relief` rewrites both together. Setting K only
at the end of generation would leave its relief solve and river initialisation seeing no
keels.

Remap rules split between the two fields. "A craton is not a belt"
(`keep_belts_off_cratons`, and `MAJORITY_HISTORY` in `coarsen_cells`) reads K > 0. "A craton
stays on continental crust" (`_keep_craton_continental`, legacy conversion, and the crust
type in `coarsen_cells`) stays on C > 0. K placed on new cells in a merge is held to the
remapped C.

| Knob | Start | Source | Tuning |
|---|---|---|---|
| `CRATON_FULL_STRENGTH_HC_M` | 25 km | existing | not tuned here |
| `CRATON_PLUME_DECRATONIZATION_RADIUS_KM` | 350 km | #1001 calibration | recheck gross keel area stripped on development seeds |
| Strain threshold and decay (new, only if G3) | 10%, 200 Myr | design choice | G3 seeds; sweep 5–20% |

## Detailed design (provisional touchpoints)

- `backend/app/surface_fields.py`: new `keeled_craton_m`, extensive (and a strain memory
  field only if G3 calls for it; the G3 script registers its own for measurement); `quad_merge.py` gives
  it the same remapper as `craton_crust_m` (#443), held to K ≤ C.
- `backend/app/cratons.py`: strength helpers, `update`, `_spend_formation_credit`,
  `_decratonize_under_plume_heads`, `retreat_allowed`, `attrite`, `_write`, `mark_belt`,
  `keep_belts_off_cratons`, ledgers, `PhaseAudit`, `diagnostics`.
- `backend/app/faults.py` (`_apply_plate_fault_relief`, shear conservation) and
  `backend/app/world.py` (fault audit account). The resisted debit and carry are computed
  in `backend/rust/src/faults.rs`. K also joins C in the rescale that follows fault
  displacement, bounded by the new C.
- `backend/app/synthetic_relief.py`: rewrite K with C.
- `lithosphere_plate.py` (`COLUMN_FIELDS`, `deform_columns`), `merge_split.py` (failed
  rifts), `rift_strength.py` and `rift_damage.py` (flank thinning), `quad_merge.py`
  (stacking overflow, new cells).
- `backend/app/orogeny.py` (per-transfer booking), `shortening.py`, `torque.py`,
  `collision_polarity.py`, `rift_damage.py`, `rift_strength.py`, `quad_tectonics.py`,
  `lithosphere_plate.py`, `sparse_quad_patch.py`, `legacy_conversion.py`,
  `hydroclimate/erosion.py`, `hydroclimate/hydrology.py`: read and write sites.
- `backend/app/merge_split.py`, `crust_transfer.py`: handover (Phase 2).
- `backend/app/persistence.py`, `sparse_quad_patch.py`: keel backfill. `stats.py`,
  `render_image.py`: keeled and cratonic area.
- Tests: `test_cratons.py`, `test_faults.py`, `test_orogeny.py`, `test_crust_transfer.py`,
  `test_persistence.py`. Docs: `docs/simulation-model/`, `docs/architecture.md`.

## Assumptions and uncertainty

- Keel is all or nothing under a given piece of crust. Real keels thin by degrees; the
  keeled share of a column stands in for that.
- Slip a craton refuses is moved to the ordinary donors on the same fault, with no limit but
  their thickness floor. One ordinary donor among many cratonic ones could be thinned much
  faster than requested. G0 cannot show this, so the Phase 1 replay reports how far ordinary
  donors exceed their requests; a limit is a later knob if needed.
- Craton against craton is measured (G5) but not designed. The model lets neither side's
  craton be consumed, so the pair stalls until the plates merge, and no edge is pushed over
  or under the other. The literature on such collisions has not been reviewed here.
- Crust moved over the mantle leaves its root behind, so thrust or flowed cratonic crust
  is unprotected where it lands.
- Handing a terrane over moves a plate boundary. How persistent boundaries and slabs
  (RFC 0023) follow is not designed here; G4 and Phase 2 must settle it.
- Volume loss by erosion is treated as real loss of cratonic crust. Isostasy lowers the
  Moho response but does not replace eroded rock.
- The erosion comparison sets a long-term model mean against one well-dated region and a
  global compilation that is not restricted to cratons. It is a sanity check, not a target.
- The #1001 denudation estimate uses an approximate area and a November 2026 model.
- Re-formation on keel-less cratonic crust has weak support; regrown roots may be thin and
  fertile. It is kept to avoid changing two things at once.
- The five gate thresholds are design choices. G1's 5 m/Myr removes about 5 km per Gyr,
  12–14% of a 35–40 km craton, which is inside the range #413 called suspect. It is well
  above Finland's cratonic bound and near the global outcrop median.

## Acceptance criteria

Gates:

- [ ] G0–G5 recorded at 1 and 0.5 Myr, and this RFC updated with each decision.
- [ ] The stripped-crust cohorts recorded at both step sizes, in the same runs as G1–G5, and
      the fallback applied or not.

Phase 1:

- [ ] A fault across a full-strength craton moves no Hc out of it (unit test).
- [ ] Across a weaker craton, the cratonic crust moved arrives on the receivers, live C is
      unchanged, and the result matches for 1 × 10 Myr and 10 × 1 Myr without a binding
      cap.
- [ ] A decratonized column keeps C and its date, and behaves as an ordinary column of the
      same Hc and Hm in strength, rift resistance, retreat and jamming, on both sides of a
      contact.
- [ ] A cell that exports and receives equal Hc still books its cratonic export.
- [ ] A mixed donor with C > K keeps K / Hc through a fault transfer, and K ≤ C.
- [ ] Each writer in the contract table is tested on its gross flows before the phase audit
      settles, including both suture paths: no share of C is both placed and booked to a sink.
- [ ] Beside a keeled donor, an ordinary donor makes up the refused volume, and the receiver
      gets what it would with no craton. With only keeled donors, it gets only what they gave.
- [ ] With receiver demand binding and no cap or floor binding, the mixed two-donor case
      matches for 1 × 10 Myr and 10 × 1 Myr.
- [ ] With synthetic relief on, a new world has K = C and both ledgers open balanced.
- [ ] Merging two fully keeled cells, and saving and reloading, keeps 0 ≤ K ≤ C ≤ Hc.
- [ ] Crust and keel ledgers balance to 1e-9 of the live value; `audit_clipped_m3` and
      `fault_clipped_m3` each under 0.1% of live craton per Gyr, and so is the sum of the
      absolute unexplained residuals of every audit, for **both** ledgers, so that `unattributed_m3` cannot hide
      a missing transfer by netting.
- [ ] Gross keel area stripped by plume heads is 5–10% per Gyr, pooled over the development
      seeds (the #1001 rule). Formation, other losses and net change are reported
      separately. This restates #1003's "keel area falls" as gross.
- [ ] Old saves load with intact keels on cratonic columns.
- [ ] Step time within 2% of baseline; compressed save size growth under 2%.

Phase 2, if G4 selects it:

- [ ] A handed-over terrane's cells belong to the overrider with C, K and date unchanged,
      and ledgers close with exact areas (unit test, including a rotated partial overlap).
- [ ] A replay reports continental area, land and runtime against `main`.

Gated items:

- [ ] #413, #348, #493 and #331 each have a recorded decision.
- [ ] After mechanisms and knobs are frozen, the three `heldout` `t0` worlds of
      `bin/debug/build_save_corpus.py` are scored once against the thresholds, at 1 Myr with
      the gates' evolution flags (`generate_world` otherwise defaults to other split
      settings): 500 Myr for the two density-1 worlds and 200 Myr for the density-4 world, to limit
      its cost (the corpus builder estimates 2 hours to reach that age).

## Falsification criteria

- If less than 25% of the plume-stripped cohorts survives or is rekeeled 100 Myr later,
  "crust survives keel loss" is not what the model does. The losses by writer say which to
  revisit (see the fallback above).
- If gross keel area stripped leaves 5–10% per Gyr, compare with `origin/main` on the same
  commit and seeds. Only a difference from that control implicates the split; then
  recalibrate the plume radius.
- If G0 finds faults clip under 0.01% of craton per Gyr, #1312 is a correctness fix with no
  visible effect, and no replay improvement should be claimed for it.
- If G1 is at or below 5 m/Myr, #413's premise is wrong for current main.
- If G2 finds neither relief quantity holds under any single change, the model does not
  concentrate deformation against cratons, and that needs its own RFC.

## References

- <a id="ref-clark2000"></a>Clark, M. K., & Royden, L. H. (2000). Topographic ooze:
  Building the eastern margin of Tibet by lower crustal flow. *Geology*, 28(8), 703.
  [doi:10.1130/0091-7613(2000)28<703:TOBTEM>2.0.CO;2](https://doi.org/10.1130/0091-7613(2000)28%3C703:TOBTEM%3E2.0.CO;2)
- <a id="ref-gernon2024"></a>Gernon, T. M., Hincks, T. K., Brune, S., Braun, J., et al.
  (2024). Coevolution of craton margins and interiors during continental break-up.
  *Nature*. [doi:10.1038/s41586-024-07717-1](https://doi.org/10.1038/s41586-024-07717-1)
- <a id="ref-hall2020"></a>Hall, A. M., Putkinen, N., Hietala, S., Lindsberg, E., et al.
  (2021). Ultra-slow cratonic denudation in Finland since 1.5 Ga indicated by tiered
  unconformities and impact structures. *Precambrian Research*.
  [doi:10.1016/j.precamres.2020.106000](https://doi.org/10.1016/j.precamres.2020.106000)
- <a id="ref-jordan1978"></a>Jordan, T. H. (1978). Composition and development of the
  continental tectosphere. *Nature*, 274, 544–548.
  [doi:10.1038/274544a0](https://doi.org/10.1038/274544a0)
- <a id="ref-lenardic2003"></a>Lenardic, A., Moresi, L.-N., & Mühlhaus, H. (2003).
  Longevity and stability of cratonic lithosphere: Insights from numerical simulations of
  coupled mantle convection and continental tectonics. *Journal of Geophysical Research:
  Solid Earth*, 108(B6), 2303.
  [doi:10.1029/2002JB001859](https://doi.org/10.1029/2002JB001859)
- <a id="ref-pearson2021"></a>Pearson, D. G., Scott, J. M., Liu, J., Schaeffer, A., et al.
  (2021). Deep continental roots and cratons. *Nature*.
  [doi:10.1038/s41586-021-03600-5](https://doi.org/10.1038/s41586-021-03600-5)
- <a id="ref-portenga2011"></a>Portenga, E. W., & Bierman, P. R. (2011). Understanding
  Earth's eroding surface with ¹⁰Be. *GSA Today*, 21(8), 4–10.
  [doi:10.1130/G111A.1](https://doi.org/10.1130/G111A.1)
- <a id="ref-tetreault2014"></a>Tetreault, J. L., & Buiter, S. J. H. (2014). Future
  accreted terranes: A compilation of island arcs, oceanic plateaus, submarine ridges,
  seamounts, and continental fragments. *Solid Earth*, 5, 1243–1275.
  [doi:10.5194/se-5-1243-2014](https://doi.org/10.5194/se-5-1243-2014)
- <a id="ref-zhu2012"></a>Zhu, R., Xu, Y., Zhu, G., Zhang, H., Xia, Q., & Zheng, T.
  (2012). Destruction of the North China Craton. *Science China Earth Sciences*, 55,
  1565–1587. [doi:10.1007/s11430-012-4516-y](https://doi.org/10.1007/s11430-012-4516-y)
