# Phase 1 — Implement SPACE for river erosion and deposition

[Lake & River](../0024-edge-river-channels.md) · [Original request](https://github.com/adubey/mantle-bloom/issues/367) · [Release tests](#release-tests)

**Proposed implementation, pending its own approval.** A river
flowing out of the mountains may pick up sediment faster than it
deposits it. Farther downstream the same river can build a plain.
We want the model to predict where that switch happens. Today a
reach above the speed cutoff cannot deposit even if its load doubles.

Replace the water-routed river rule in
[`apply_erosion`](../../backend/app/hydroclimate/erosion.py) with a
coupled calculation of exposed rock, mobile cover and downstream
sediment flux. Keep the existing water route, discharge and outlet
geometry. We can test this on fixed channels independently of the
lake diagnoses. Changing the bed will affect later drainage in a
live world, so test that feedback separately.

## One reach

Use the mixed bedrock and alluvium equations of
[[Shobe et al., 2017]](../0024-edge-river-channels.md#ref-shobe2017)
with the simulator’s existing rock-equivalent volumes. Take no
porosity correction and discard no fines. Loose cover is already
part of the crust. A deposit increases that share and the parent
column by the same thickness. Count the rock once.

| Input | Meaning |
|---|---|
| A | Node accounting area in m². Use the same area to convert thickness to volume and back at that node. |
| Q | Water discharge in m³/yr, converted from m³/s. Exclude the erosion-only breach surge. |
| J | Incoming solid volume per year in m³/yr, including the local water-routed rain and weathering supply once at the entrance. |
| R | Bare river demand in m/yr from [the current stream-power rule](../../backend/app/hydroclimate/river_incision.py), before cover, strength and shared limits. |
| H | Mobile cover in m of rock equivalent. H is nonnegative. |
| H₀, V | Cover scale in m and effective settling velocity in m/yr. |

For flowing water start with these rates in m/yr. The exposed
fraction f is between zero and one.

    f  = exp(−H / H₀)
    Eᵣ = R f × craton_keep       bedrock removed
    Eₛ = 5 R (1 − f)             cover picked up
    D  = V Jout / Q             sediment returned to the bed

Thin cover leaves patches of rock exposed. At H = H₀ about 37% of
the bare rate remains. This resolves an ambiguity in #367. The
exponential applies to the exposed fraction. Covered patches stay
protected. Requiring zero erosion over the whole cell whenever H
is positive would restore the switch we want to remove.

**Solve deposition and outflow together.** Treat the reach as well
mixed. Use the actual, limited removal rates in the balance. With
all sediment leaving by deposition or downstream transport,

    Jout + A D = J + A (Eᵣ + Eₛ)
    Jout = (J + A (Eᵣ + Eₛ)) / (1 + A V / Q)
    dH/dt = D − Eₛ                    river contribution
    d(crust thickness)/dt = D − Eₛ − Eᵣ   river contribution

This is a cell-scale approximation to SPACE. A V / Q is dimensionless. With V = 0 pass the entire load. For a
dry reach suppress river removal and settle the arriving load
locally. At a terminal node hand the remainder to the existing
sink exactly once. Preserve lake capture settings, closed-basin
handling and beach spreading.

**Worked example.** Let A be 1 km², Q be 5 million m³/yr and V be
5 m/yr. Half the supplied solid volume settles. On a fully covered
bed with negligible rock cutting and 10 m³/yr picked up, incoming
loads of 2, 10 and 22 m³/yr produce deposits of 6, 10 and 16 m³/yr.
Cover thins, holds steady, then grows. With exposed rock, distinguish
the onset of cover growth (D > Eₛ) from net bed rise (D > Eₛ + Eᵣ).

## Downstream implementation

1. Add a river sediment solver beside [river incision](../../backend/app/hydroclimate/river_incision.py).
   Keep the old path as the comparison during development. Give the
   new solver river demand before the common cover strip. Remove
   the same demand from that strip and from the old routed load.
2. Preserve the glacier’s first claim. Share the remaining neighbor
   drop and removable crust between river and other land demands.
   Reserve cover and substrate separately, prorating simultaneous
   demands that exceed either inventory and then enforcing the
   shared cap. Apply rock strength once. Route only actual removals.
   Keep the other processes’ transport rules.
3. Visit each reach in upstream order, including spill edges. Solve
   for the closing cover implicitly over each interval, evaluating
   erosion and deposition together. Split at supply changes or an
   exhausted stock. Refine locally until integrated volumes converge
   under halving. Send the timed outgoing volumes to the next reach
   in the same sweep. Reject unresolved cycles or failed solves.
   A long step must never spend future deposits on an earlier cut.
4. Carry continental volume with each source. Mix incoming and
   newly detached material and split its tag in the same proportions
   as the load. Debit entrained cover at its own composition. Use
   the recipient area for thickness. Retain consolidation, remapping
   and the separate records of cap losses and sinks. If later
   spreading redirects deposits, update the receiving cover and
   subtract the redirected share at its source.
5. Retire the river uses of `DEPOSITION_SPEED_THRESHOLD`,
   `DEPOSITION_FRACTION` and speed-gated `retain_fraction`. Set
   `is_river_depositing` on river-sized nodes with net cover gain
   from river exchange. Migrate delta redirection and the
   [riparian boost](../../backend/app/hydroclimate/geology.py).
   Grow channel depth from actual river cutting and pickup, then
   apply infill once. Preserve glacier and scour contributions.
   Update erosion budgets, [their diagnostic](../../bin/debug/measure_erosion_budget.py)
   and the [model guide](../../docs/simulation-model/lakes-and-rivers.md).

## Calibration and fallback

Start with the current bare coefficient and the existing
[5× cover erodibility](../../backend/app/hydroclimate/mobile_cover.py).
Use H₀ = 1 m and V = 5 m/yr from the mixed test in
[Shobe et al., Table 1](https://doi.org/10.5194/gmd-10-4577-2017).
These are **numerical starting points**. That test used 100 m node
spacing. Here H and V describe exchange averaged over a whole
cell. A narrow river may occupy only a small part of it. Halve and
double H₀ and V separately and repeat at terrain densities 4 and 8.
If the qualitative result depends on resolution, stop and revisit
the represented area before adopting either value.

Scale V by the nonnegative `river_deposition_multiplier`, default
1.0. Higher values favor retention. Zero disables settling along a
flowing reach. Preserve the API and existing saved fields. No new
persistent arrays are needed.

Start with this reach solve on the existing graph. If downstream
integration is too costly, try one implicit solve per interval
of constant forcing and rerun the same tests. If accuracy or cost
still fails, retain the current model. A different channel footprint,
abrasion by moving grains and powered outlet cutting require separate
decisions. Tight regional calibration can follow a successful release.

## Release tests

These are proposed thresholds for review. Allow three attempts per
check once approved, independent of the startup budget.

- **Local behavior.** In [erosion tests](../../backend/unit_tests/test_erosion.py)
  recover the current bare demand to rounding at zero cover and
  zero incoming load before redeposition. Test the exposure curve,
  dry, terminal and zero-settling cases, and the worked example.
  At fixed flow and slope above the old speed cutoff require rising
  deposition with load and a change in sign of net bed growth that
  the control misses.
- **Balance and steps.** On an unequal-area catchment include a
  confluence, a lake and a coast. Require removed volume to equal
  deposits plus declared sinks for both rock and continental rock
  within 10⁻⁹ × max(1 m³, throughput). Bound the tag by its parent.
  On prescribed forcing compare one 1 Myr step with ten 100 kyr
  steps. Require elevation change, cover change and integrated outlet
  volume to agree within 1% of the larger magnitude, with absolute
  allowances of 1 mm for each height and 1 m³ for volume. Check
  cumulative exports and mean flux over the same million years.
- **World comparison.** Extend the [erosion budget diagnostic](../../bin/debug/measure_erosion_budget.py)
  for a paired run against pinned `origin/main` on development
  seeds 910211954 and 317739385. Use the [generated settings](reporting.md#schedules-and-cohorts)
  and compare 100 kyr with ten 10 kyr steps. Publish land area,
  crust and mantle thickness, cover, deposits by pathway, lake
  area, outlet changes and timing in the implementing issue’s
  analysis report. Freeze settings before scoring the project’s
  held-out cohort once. Report any unexplained balance failure or
  reversal under finer steps as a blocker.
- **Integration and cost.** Check riparian and delta behavior,
  channel fill, old save loading and the multiplier at 0, 1 and 2.
  Expect linear work in reaches at fixed interval count. Time the
  complete erosion call with and without the change over three
  matched repeats. The median added time per step must fit one
  additional `route_downstream` sweep on that same graph. Report
  peak memory and confirm no new saved state.
