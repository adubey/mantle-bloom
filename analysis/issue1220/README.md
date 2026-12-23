# Issue 1220: where the water is (reservoirs and residence time)

Evidence for the lesson at `/lessons/water`. The numbers below come from `pilot.json`, made by

```bash
backend/.venv/bin/python bin/debug/build_water_lesson.py --save "$HOME/Documents/Mantle-Bloom Saves/earth-etopo2022.bloom" \
    --pilot --candidate 4 --years 1 --sensitivity-years 5 --max-passes 8 --out analysis/issue1220/pilot.json
```

Input: `earth-etopo2022.bloom`, SHA-256 `44ccb178a25fc5d8d40f6d5a162273e752d7b31fee5ed173d8c34fcd2f971ff6`, built with `bin/debug/build_earth_save.py`
(66 plates, 124,564 nodes; it is not in the B2 bucket and is not committed). Engine revision `30191db065` (working tree clean when it ran, `engine_dirty: false` in `pilot.json`).
The pilot took 32 s for both scenarios and peaked at 1.12 GB.

## Pilot table (baseline and +4% sunlight)

| Reservoir | Baseline stock (km³) | Baseline outflow (km³/yr) | Baseline | +4% stock (km³) | +4% outflow (km³/yr) | +4% |
|---|---:|---:|---|---:|---:|---|
| Atmosphere | 8,257 | 4.967e+05 | 6.07 days | 9,901 | 5.927e+05 | 6.10 days |
| Liquid ocean | 1.339e+09 | 4.903e+05 | 2,730 years | 1.339e+09 | 5.849e+05 | 2,289 years |
| Rivers | 306.6 | 3.596e+04 | 3.11 days | 324.5 | 4.061e+04 | 2.92 days |
| Lakes and lake ice | 8,597 | 1,531 | still filling | 9,915 | 1,894 | still filling |
| Glaciers and ice sheets | 2.173e+07 | 4.837e+04 | still draining | 2.173e+07 | 6.687e+04 | still draining |

Stocks are water-equivalent volumes (the mean of opening and closing for the land rows, the opening liquid inventory for the
ocean, the seasonal mean for the air). Outflows are the water that leaves each reservoir's own boundary, per model year
(`backend/app/hydroclimate/reservoirs.py` lists exactly which terms).

## Land rows: balances and interval sensitivity (baseline)

| Reservoir | Opening (km³) | Closing (km³) | Storage change / exits | Re-derived imbalance (m³) | Guard loss (m³) | 5-year residence time (years, only when that interval also qualifies) |
|---|---:|---:|---:|---:|---:|---:|
| Rivers | 232 | 381.2 | 0.00415 | +0.00555 | 0 | 0.008301 |
| Lakes and lake ice | 0 | 1.719e+04 | 11.2 | +0.00195 | 0 | - |
| Glaciers and ice sheets | 2.175e+07 | 2.172e+07 | 0.798 | -4 | 0 | - |

Only the rivers qualify. The ETOPO bootstrap starts the lakes empty (they fill during the year) and starts the ice from the
ETOPO surface-minus-bed difference, far out of balance with the model's own climate, so the ice drains. Both rows show their
stock and outflow with a "still filling" or "still draining" status and no quotient; that is the honest reading of this world.
The rivers' 1-year and 5-year residence times agree to 2.7%.

## Decisions the pilot made

1. **Guided experiment.** +4% sunlight moves the atmosphere's residence time from 6.072 to
   6.101 days (stock and outflow both rise about 20%), so the planned 0.2-day rule fails
   and is not relaxed. The prediction moves to the ocean (2,730 to 2,289 years, -16.2%, rule: at least 5% and qualified at both
   settings, fixed before the second run). The atmosphere is reported as "about the same time" (plan amendment v2.1 on #1220).
2. **Recycling convergence.** Recycling follows a step function of the Köppen class, so the rain field has a deterministic floor of
   about 0.2% between passes (the same input gives identical output). The rain-field bound is 0.5% (planned 0.1%) and a pass's lagged
   rain is damped 0.5 toward its input (undamped, a generated world falls into a two-pass cycle). The residence-time rules are bounds
   (atmosphere under 0.05 day, others within 0.5%) with no display-equality test, which a 0.02% change across a rounding edge defeats.
   Pass-to-pass rain change (%), baseline: -, 2.94, 1.36, 0.76, 0.48, 0.33; +4%: -, 3.24, 1.54, 0.82, 0.52, 0.34, 0.27.
3. **Ocean boundary.** The moisture grid's ocean and the connected ocean that holds the stock are checked in both directions: connected-ocean
   evaporation the moisture grid calls land (which the quotient would drop) and moisture-ocean evaporation the connected ocean excludes
   (enclosed basins). Both are 0.00% in both scenarios, inside the 1% limit for each.
4. **Groundwater.** `groundwater_share` is 0.0, so the bypass is 0 m³; the row reads
   "Water stored underground: not modelled".
5. **Atmosphere.** Seasonal residence times (days), baseline 6.0552, 6.0886; +4% 6.0843, 6.1178. The annual value is the ratio of seasonal means.

## Stock provenance

The river row's opening stock is the routing ledger's own `initial_storage_m3` (232 km³ at baseline), which the solve reconstructs from
the previous state. `pilot.json` also records `saved_plates_river_water_m3` and `saved_plates_lake_water_m3` (both 0 here): what the
saved plates hold before any hydrology has run. They differ because the ETOPO bootstrap stores no standing river or lake water.

## What the engine cannot honestly show

No groundwater stock or underground travel time, no soil-water store, no water in living things, no floating sea-ice inventory, and
no separate seasonal-snow store. The atmosphere, ocean and land ledgers have different accounting boundaries, so their rows are not
asked to sum to one closed global budget. The climate stops are prepared model runs from one starting planet; they are not the
planet's eventual state after thousands of years of that climate.
