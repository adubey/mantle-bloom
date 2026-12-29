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
| #331 | A docking terrane is stacked onto the overrider and its craton label is lost or spread | Too weak | Read from the code; frequency low |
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
3,824 M km³.

### Keel and crust (#1003)

A plume head strips craton within 350 km of its centre by zeroing `craton_crust_m`. Hc is
kept, but the column also loses its formation date, and its crust leaves the craton ledger
for the `decratonized_m3` sink. [Design principle 7](../docs/design-principles.md) says to
keep crust and keel apart.

### Docking (#331)

Cells dragged in behind their own plate's slab (`ctx.terrane`) are removed from their plate
and their column is placed on existing cells. At a polarized front,
`crust_transfer.transfer_column` books the cratonic crust that arrives as
`collision_reworked_m3`, so it becomes ordinary orogenic crust. Without an upper plate,
suture accretion does the same, and only a relocated terrane keeps its craton whole. The
issue says #321 carries a terrane's craton with its crust. It does not on `b11f374c`: PR
#333, which proposed continental terrane docking, was closed unmerged, and the shared
docking that landed (#590, #598) is for plateau and arc crust.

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
cratons. Since then the plate forces, rifting and boundaries have all changed (RFCs 0018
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

1. **Crust** (`craton_crust_m`, m) is provenance: how much of the column is cratonic crust.
   It changes by formation, or by a process that physically moves or consumes crust.
2. **Keel** (new, `craton_keel_fraction`, in [0, 1]) is protection: the share of the
   cell's area that still has a root.
3. All mechanics read **keeled crust**, K = `craton_crust_m` × `craton_keel_fraction`.
   Strength is s = clip(K / 25 km, 0, 1). Erosion, rifting, stretch donation, shortening,
   orogenic flow, melt, delamination, boundary retreat, the collision brake, keel buoyancy,
   fault relief and belt marking use K or s. Ledgers and provenance read
   `craton_crust_m`.
4. Every writer that moves or removes Hc on a cratonic column either carries the cratonic
   share with it, or books what it consumed to a named account. The phase audits stay as a
   check: what they clip should be near zero.

### Phase 1 (MVS): fault conservation (#1312)

This is solution 5 of RFC 0002. A donor's cratonic share ρ = `craton_crust_m` / Hc stays
constant while it gives. With r the unresisted debit rate (m/Myr) and keel fraction k, the
thickness follows dHc/dt = −r (1 − s), with s = k ρ Hc / H*, H* = 25 km. While s < 1,

    Hc(t) = [1 − (1 − a Hc₀) exp(a r t)] / a,   a = k ρ / H*

The debit over the step is Hc₀ − Hc(t), floored at the minimum crust. With a = 0 it is
r t, today's value. With s = 1 it is zero. The result does not depend on how the step is
divided, except where receiver headroom binds, as today.

Scale check: r = 2,000 m/Myr, Hc = 35 km, craton 12.5 km, k = 1, t = 10 Myr gives
11,575 m debit, against 20,000 m with no craton.

Each receiver gets craton in proportion to the Hc volume it receives, capped at its new Hc,
with the oldest contributor's date. Volume in equals volume out. Anything still clipped is
booked to a new `fault_clipped_m3` account.

### Phase 1 (MVS): keel and crust (#1003)

- A plume head sets `craton_keel_fraction` to 0 and leaves `craton_crust_m` and
  `craton_formed_years`. It records the area in `decratonized_area_m2`, as now.
  `decratonized_m3` stops being written; it stays in the ledger so old saves balance.
- Formation sets `craton_crust_m` to Hc and the keel to 1. On a column that already holds
  cratonic crust, it books only the difference to `formed_m3` and keeps the older date.
  Keeping re-formation possible under the same clock and budget leaves the #1001
  calibration unchanged.
- Keel-less cratonic crust can flow, melt, delaminate and retreat like ordinary crust. Each
  of those writers books the cratonic share it takes to its existing account, in proportion
  (`cratons.thin_with_column`). Crust it moves to another column loses the label, as suture
  crust does today; the crust that stays keeps it.
- A keel inventory balances beside the crust ledger, in m²: initial + formed −
  decratonized − consumed with its crust = live, where live is Σ k × area.
- Hm is unchanged. Thinning Hm on keel loss is left out: the model's cratonic keel is
  already a buoyancy term (RFC 0008), which now reads K.

### Phase 2: docking as cells (#331)

When a continental terrane front has a continental overrider, the part of each terrane cell
that the overrider does not already cover is handed to the overrider by exact area, with
its column, keel, provenance and mantle lithosphere. The plate boundary moves to the
terrane's outer edge. The covered part is placed as today, but now carries its craton
crust and keel share to its receivers. This reuses the area remap of `quad_merge.merge`.

Fallback ladder:

1. Hand over uncovered area (above).
2. If remap cost or overlap handling fails: keep stacking and carry craton crust through
   `transfer_column` and suture placement. The craton survives but is spread out.
3. If that fails gate G4: leave the behaviour and document the loss account.

### Gated: erosion (#413), relief (#348), formation (#493)

No model change is chosen until its gate.

- **Erosion.** If G1 finds a plausible rate, the outcome is a documented rate in m/Myr and
  no change. If it is too high, attribute it to the erosion source (river, glacier,
  weathering, seismic, coastal, flattening) and revise this RFC with the fix.
- **Relief.** #340's "rise against `main`" no longer has a meaning. The proposed
  replacement is absolute: within 300 km of a convergent-facing craton edge, (a) mean
  relief on the non-cratonic side exceeds the mean over all non-cratonic continental crust,
  and (b) the cratonic side stands lower than the non-cratonic side. **This changes an
  agreed target and needs the owner's approval; merging this RFC gives it.**
- **Formation.** If G3 finds deforming hosts often win the budget, reset
  `stable_continental_myr` when a column's strain-driven |ΔHc|/Hc, integrated over time,
  passes a threshold within the clock. A running total, not a per-step test, keeps it
  independent of step length.

### Diagnosis gates

One new script, `bin/debug/measure_craton_rfc0026.py`, records all four on the same runs.
Development seeds: 326494039 and 111065103 (#1001). Held-out: the three `heldout` `t0`
worlds of `bin/debug/build_save_corpus.py` (two at node density 1, one at 4), scored once. Runs are 500 Myr at
1 Myr steps, repeated at 0.5 Myr. Iteration budget: 3 per gate.

| Gate | Measures | Decision (thresholds are design choices) |
|---|---|---|
| G0 faults | Craton volume and area the fault audit clips, per Gyr | Phase 1 proceeds at any size; the figure sets the expected change |
| G1 erosion | Area-weighted denudation of keeled craton, m/Myr, by source | Mean ≤ 5: plausible, no change. Above 5: propose a fix |
| G2 relief | The two relief quantities above | Both hold: close as a metric problem. Otherwise test the brake (`craton_drag_multiplier`) and `CRATON_FLOW_RESISTANCE`, one at a time |
| G3 formation | Share of formed area whose host gathered more than 10% strain in its 200 Myr window, following columns through remaps | Above 25%: add the strain reset. Otherwise no change |
| G4 docking | Share of craton loss from terrane fronts, and how often a front has uncovered area | Uncovered area on under 10% of cratonic fronts: take ladder step 2 |

### Cost, saves and knobs

One float per node; no new per-step search. The fault change adds a few array operations
per active fault. Docking handover is per front and rare. Phase 1 must stay within 2% of
baseline step time.

Old saves: a missing node field is normally filled with its default, which would leave every
craton without a keel. A load-time backfill instead sets `craton_keel_fraction` to 1 where
`craton_crust_m` > 0. Columns stripped before this change stay ordinary.

| Knob | Start | Source | Tuning |
|---|---|---|---|
| `CRATON_FULL_STRENGTH_HC_M` | 25 km | existing | not tuned here |
| `CRATON_PLUME_DECRATONIZATION_RADIUS_KM` | 350 km | #1001 calibration | recheck keel area loss on development seeds |
| Strain reset threshold (new, only if G3) | 10% | design choice | G3 seeds; sweep 5–20% |

## Detailed design (provisional touchpoints)

- `backend/app/surface_fields.py`: new `craton_keel_fraction`, extensive remap.
- `backend/app/cratons.py`: `strength` and helpers read keeled crust; new keeled-crust
  accessor; `update`, `_decratonize_under_plume_heads`, `retreat_allowed`, `attrite`,
  `mark_belt`, ledger accounts, `diagnostics`.
- `backend/app/faults.py`: `_apply_plate_fault_relief`; `backend/app/world.py`: the fault
  audit's account.
- `backend/app/orogeny.py`, `backend/app/shortening.py`, `backend/app/torque.py`,
  `backend/app/quad_tectonics.py`, `backend/app/lithosphere_plate.py`,
  `backend/app/sparse_quad_patch.py`, `backend/app/hydroclimate/erosion.py`,
  `backend/app/hydroclimate/hydrology.py`: read sites.
- `backend/app/crust_transfer.py`, `backend/app/quad_merge.py`: carry and handover.
- `backend/app/persistence.py`, `backend/app/sparse_quad_patch.py`: keel backfill. Overlays in `backend/app/render_image.py`.
- Tests: `test_cratons.py`, `test_faults.py`, `test_crust_transfer.py`,
  `test_persistence.py`. Docs: `docs/simulation-model/`, `docs/architecture.md`.

## Assumptions and uncertainty

- Keel is all or nothing under a given piece of crust. Real keels thin by degrees; a
  fraction of area stands in for that.
- Volume loss by erosion is treated as real loss of cratonic crust. Isostasy lowers the
  Moho response but does not replace eroded rock.
- The erosion comparison sets a long-term model mean against one well-dated region and a
  global compilation that is not restricted to cratons. It is a sanity check, not a target.
- The #1001 denudation estimate uses an approximate area and a November 2026 model.
- Re-formation on keel-less cratonic crust has weak support; regrown roots may be thin and
  fertile. It is kept to avoid changing two things at once.
- The five gate thresholds are design choices.

## Acceptance criteria

Gates:

- [ ] G0–G4 recorded at 1 and 0.5 Myr, and this RFC updated with each decision.

Phase 1:

- [ ] A fault across a full-strength craton moves no Hc out of it (unit test).
- [ ] Across a weaker craton, the craton moved arrives on the receivers, live craton volume
      is unchanged, and the result matches for 1 × 10 Myr and 10 × 1 Myr without a binding
      cap.
- [ ] A decratonized column keeps its cratonic crust and date, and has zero strength, rift
      resistance and jamming.
- [ ] Crust ledger and keel-area inventory balance to 1e-9 of the live value;
      `audit_clipped_m3` and `fault_clipped_m3` each under 0.1% of live craton per Gyr.
- [ ] Keel area falls 5–10% per Gyr, pooled over the development seeds, at default
      multipliers.
- [ ] Old saves load with intact keels on cratonic columns.
- [ ] Step time within 2% of baseline; save size growth under 2%.

Phase 2:

- [ ] A docked terrane's uncovered cells belong to the overrider with column, keel and date
      unchanged, and the overrider's area grows by that area (unit test).
- [ ] Ledgers close with exact areas; replay reports continental area, land and runtime
      against `main`.

Gated items:

- [ ] #413, #348 and #493 each have a recorded decision, and any change it calls for meets
      the thresholds in its gate on the held-out worlds.

## Falsification criteria

- If keel-less crust is mobilised so fast that decratonized crust is gone within 100 Myr,
  "crust survives keel loss" is not what the model does. Revisit which writers treat
  keel-less crust as ordinary.
- If keel area loss leaves 5–10% per Gyr after the split, decratonization was relying on
  the conflation. Recalibrate the plume radius before anything else.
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
