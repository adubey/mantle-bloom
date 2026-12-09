# 8. Ledgers

[Back to the Simulation Model index](../simulation-model.md) · Previous: [Interfaces between layers](interfaces.md) · Next: [Other topics](other.md)

![Craton view: deep red cratons predate the run, orange formed during it, grey is ordinary continental crust, teal is belt crust, dark blue is oceanic. Every change in these areas is booked in the craton ledger.](../img/user-guide/craton.png)

*Craton render (`view=craton`, Behrmann) of `earth-etopo2022.bloom`. Destruction is recorded
per mechanism in `World.craton_ledger`, and `cratons.balance_error_m3` checks the books
against the live volume.*

## What a ledger is

A ledger is the model's double-entry habit: whenever a process moves rock, water, ice, or
sediment across a boundary, both sides write the amount down, and a residual reports whatever
did not balance. A ledger that closes to round-off is the strongest evidence that a process
conserves what it claims to conserve. A growing residual is a bug with a number attached.

Ledgers are per-step unless noted, and most are exposed on the step's fields or in the Stats
window rather than drawn on a map. The craton view above is the exception: it colours the
state that the craton ledger accounts for.

## The main ledgers

| Ledger | Books | Watch it when |
|---|---|---|
| Rock volume (`/range`) | Change in volume = crust added − sediment out − edge exchange − flexural deflection (`rock_added_m3`, `sediment_out_m3`, `edge_out_m3`, `flexure_m3`) | A range gains or loses height with no visible cause |
| Craton (`World.craton_ledger`) | One account per destruction mechanism: rifting, subduction, delamination, collisional reworking, erosion, topology removal; `audit_clipped_m3` kept apart, `unattributed_m3` should stay near zero | Cratons vanish; a step losing more than `CRATON_EVENT_FRACTION` of live cratons also hits the Event Console |
| Lake water (`lake_water_ledger`) | Storage change, evaporation and sublimation, overflow leaving lakes, internal transfers, pre-routing residual (m³) | A lake fills or drains without rain or spill to explain it |
| River water (`river_water_ledger`, `land_water_ledger`) | Reach storage closure, rain, melt, evapotranspiration, ocean export, and any exported overflow that could not reach the ocean | Discharge appears or disappears between two cells |
| Glacier water (`glacier_water_ledger`, per-body ice ledgers) | Frozen precipitation in, meltwater, calving and overflow out; closes to round-off per body | Ice area and meltwater discharge disagree |
| Slab (`World.slab_ledger`, RFC 0023) | Subducted cells routed to contact fronts or slab inventory, committed at the end of the deform pass | Material disappears at a convergent boundary |
| Atmosphere (LFPM) | Evaporation, effective rain, vegetation recycling, residence time; residuals for grid-child transfer and the remap to the consumer grid | Global rain does not match global evaporation over a step |
| Erosion and deposition | Net elevation change per cell, kept on `World.erosion_cache` for the `geomorph` view | A coast speckles or a plain silts up (see issue #122) |

## A worked example: the range in numbers

The warm, wet range run behind [Lakes and rivers](lakes-and-rivers.md) closed 1.6 million
years with about 560,000 km³ of crust added by collision, about 463,000 km³ of sediment
carried out, about 1,800 km³ exchanged at the edges, and about 77,000 km³ of flexural
deflection. The point of reading those four numbers together is that none of them is
optional: a model that only tracked the first would invent or destroy roughly a fifth of the
range. The same discipline on the planet is why lake overflow that cannot reach the ocean is
reported with its volume and node instead of being quietly dropped.

## Reading a residual

A residual near zero at machine precision means the books close. A small, steady residual
usually names a real, modelled loss (transit loss, edge export) that belongs in the account.
A residual that jumps in one step names the step, and usually the seam, to investigate first —
return to [Interfaces between layers](interfaces.md#when-a-seam-is-the-bug). Ledger history
for a save can be replayed offline; see the craton and crust-budget debug scripts.

## Detailed reference

- [Hydrology](hydrology.md) — lake, river, land-water, and glacier ledger definitions in
  place; [Tectonics](tectonics.md) — craton and slab accounting.
- [Craton scripts](../debugging/scripts-cratons.md), [Crust budgets](../debugging/scripts-crust-budgets.md),
  [Water and ice scripts](../debugging/scripts-water-ice.md) — offline ledger tooling;
  [Mountain-range view](../mountain-range.md#grid) — the range rock-volume ledger.
