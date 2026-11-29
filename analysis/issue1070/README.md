# RFC 0022 G0: surface fluxes and climate baseline

Source and runtime inventory on `origin/main` commit
`e85dc387f1b23b6c2f61d49e14a31421747b6eb2`. The registered saves match their recorded
SHA-1 values. This is a static-snapshot benchmark: no simulation step or step size applies.
The measurements and audit below establish the G0 baseline and coupling seam; they do not
implement production climate changes.

## Surface-water ownership audit

| Source/process | Climate-side source | Surface-side debit and units | Timing, ownership, mismatch |
|---|---|---|---|
| Open ocean | `climate.compute_humidity` initializes ocean humidity from saturation humidity (`g/kg`), then advects it. | No ocean inventory/debit in the land-water ledger. | A humidity boundary condition, not an evaporation flux. There is no atmospheric column-water inventory or ocean-to-air transfer to close against precipitation. |
| Lakes and inland seas | `_land_moisture_source` multiplies `clip(lake_depth / 20 m, 0, 1)` by open-water humidity and a 0.5 lake or 1.0 sea factor; zero below the freeze point. Output is humidity-equivalent `g/kg`, with no time unit. | `compute_hydrology` supplies open-season evaporation in `m/yr` and ice-season sublimation in `m/yr`; `lakes.solve_lakes_prognostic` integrates the actual wet area over the interval and records `m³` evaporation/sublimation in its phase ledger, which is carried once into `LandWaterLedger`. | Climate samples opening lake depth and air temperature before hydrology updates the lake. The actual, area- and time-integrated debit is not the same quantity as the humidity proxy. Freeze-season open-water loss is reduced by the ice-free fraction; sublimation is separately debited from lake water/ice. |
| Rivers | `_land_moisture_source` uses `clip(channel_depth / 50 m, 0, 1) * 0.15 * HUMIDITY_INDEX_G_KG` (`1.845 g/kg`); it is zero below freezing. | Hydrology applies a temperature- and interval-scaled fraction to routed physical water, with a cap of 0.6, and records actual transit evaporation in `m³` in the river and land ledgers. Separate real-unit transit paths use a fixed 100 kyr reference fraction. | The atmospheric source is a same-step stand-in from persisted channel depth; the physical loss is computed later from routed water. The climate module documents the ordering and explicitly says the current step's actual loss cannot feed that climate call. Frozen-temperature suppression is similar but the source and loss are not shared. |
| Bare dry land / vegetation | `_vegetation_transpiration_source` uses previous `climate_cache.precipitation_mm`, converted through `PRECIP_MM_PER_G_KG`, and a biome weight times `VEGETATION_RECYCLING_FRACTION` (maximum 0.16). It returns humidity-equivalent `g/kg`, zero on cold start or a grid-shape mismatch. | Hydrology splits current liquid precipitation by wet fraction and ice cover. On exposed dry land it applies Budyko ET, computes `dry_et_m3` from current rain, and records it in `LandWaterLedger`. | Climate recycling is one-step-lagged and biome-weighted; the hydrology sink is current-step precipitation partition. They are not a shared actual-flux quantity, and current dry ET is not constrained by a persisted soil-water store. RFC 0016 proposes a water-limited effective store and actual transpiration debit, but its acceptance checklist still has the G1b, ledger closure, ET coupling and held-out items open. |
| Frozen inland water / glacier | Lake/river climate proxies are cut off below the freeze point. Vegetation is not explicitly frozen out, though cold biomes have very small weights. | Lake open-water evaporation uses the ice-free seasonal fraction; lake sublimation is a separate debit. RFC 0015 physical glacier/snow accounting feeds hydrology's frozen precipitation and meltwater paths. | No source contract maps surface sublimation or transpiration to a matching atmospheric source. A frozen-water source must use the appropriate liquid or ice inventory and count sublimation once. |

`erosion.apply_erosion` computes the climate snapshot before `hydrology.compute_hydrology`,
then passes node-sampled precipitation and temperatures into hydrology. Hydrology converts
rain depth to volume with node area, partitions wet, dry and ice-covered shares, and records
the land, river, lake and glacier accounts. The lake evaporation figure exposed in the
land ledger is the same lake-solver debit, not an additional evaporation operation. The
current issue is therefore a missing conservative atmosphere/surface coupling, not evidence
that the hydrology ledger subtracts lake loss twice. The climate humidity sources have no
physical flux units and cannot be equated to those debits.

Erosion consumes the resulting precipitation, wind, routed discharge and moisture fields; it
does not make another surface-water debit. Hydrology also calculates a legacy routed
`flow_accum` for geomorphic forcing with a step-scaled evaporation fraction. That auxiliary
accumulation is not the physical reservoir ledger: physical runoff, meltwater and lake
overflow losses and storage changes are recorded on the river/lake routes and in
`LandWaterLedger`. RFC 0016's effective soil-water store is proposed, not present in this
`origin/main` implementation.

### Proposed owner interface

For the RFC 0022 climate integration, keep the surface reservoirs as the sole owners of
physical water loss. Add an explicit per-cell realized surface-flux result with rates in
`kg m^-2 s^-1` (numerically convertible from `mm/yr`) and interval volumes in `m³`:

1. Climate or the coupling coordinator supplies potential lake evaporation, river
   evaporation, and land ET/transpiration demand from the climate state.
2. Hydrology/lakes/rivers allocate and cap that demand against opening liquid/ice inventories
   and soil water once RFC 0016 implements its store; apply freeze/season masks, debit each
   reservoir once, and return the
   realized flux fields plus matching ledger terms.
3. The final atmospheric solve consumes those exact realized fields as sources. A staged
   or fixed-point call is needed where the bulk flux depends on the solved humidity; no
   second physical debit is allowed. If RFC 0016's one-step transpiration lag is retained,
   the deferred transfer must be carried explicitly as pending atmosphere-bound water in
   the ledger.

This seam gives `ClimateFields` the actual source used by the atmosphere and gives
`HydrologyFields` the matching debit/available-water result. It preserves separate liquid
evaporation, ice sublimation, and water-limited transpiration terms, including the frozen
water path. It avoids treating a channel or lake depth proxy, or prior rainfall alone, as
an evaporation rate. G0 records this design for the later production coupling phase; it
does not alter `compute_climate`, hydrology, or RFC 0016's open gates.

## Static climate runtime baseline

Run on current `origin/main` (`e85dc387f1b23b6c2f61d49e14a31421747b6eb2`) with
`backend/.venv/bin/python bin/debug/benchmark_climate_snapshot.py <save> --warmups 1
--repetitions 3 --out analysis/issue1070/<name>.json`. Each timed boundary is one complete
`climate.compute_climate(world, height, width)` call. The saved `AtmosphereCFDState` was
loaded from each `.bloom` file and held fixed; `wind_model="cfd"` only selects its wind and
temperature fields. No CFD stepping or reinitialization was timed. Each object began with
saved `climate_density=4.0`; the harness set density to 1.0 and 4.0 for the requested
`90×180` and `360×720` grids.

| Save | Age | SHA-1 | Density | Diagnostic median (s) | CFD median (s) | 1.5× diagnostic ceiling (s) |
|---|---:|---|---:|---:|---:|---:|
| `mantle-bloom-seed762517225-135200000y.bloom` | 135.2 Myr | `fe140dd3e8b458fe99a4aaefefc894b6647d3200` | 1 | 0.01443 | 0.01371 | — |
| same | | | 4 | 0.19640 | 0.19511 | 0.29461 |
| `mantle-bloom-seed507012855-479000000y.bloom` | 479 Myr | `a249a559fac44e3f2b9d2dc76a1a26ca2711b659` | 1 | 0.01580 | 0.01507 | — |
| same | | | 4 | 0.20046 | 0.19620 | 0.30069 |

The mean density-4 diagnostic baseline is `0.19843 s`; the corresponding mean 1.5× ceiling
is `0.29765 s` per static climate call. On these two controls, the CFD-selected snapshot
was 0.7–2.1% faster than diagnostic at density 4. The runtime gate is therefore
`0.29765 s` at density 4 for the later four-season wind + LFPM solve; that future solve must
remain below it. Density-1 results are recorded as baseline controls, without a separate
gate threshold.

The first run's compute-budget check reported 16 GB RAM, 6.6 GB available, memory pressure
2, 10 cores, load 3.7, with no other tracked heavy run. The second reported 6.4 GB available,
pressure 2, load 5.1, also with no other tracked heavy run. Benchmark-process peak RSS was
`679,493,632` bytes for the 135.2 Myr save and `875,659,264` bytes for the 479 Myr save.
Each case used one warmup and three timed repetitions; the JSON files preserve individual
samples and the post-run load averages. `astropy_healpix` emitted its existing invalid-value
warning from `neighbours_nested` in each process; the climate measurements completed.

## Reproduction and limits

- Harness: [`bin/debug/benchmark_climate_snapshot.py`](../../bin/debug/benchmark_climate_snapshot.py).
- Per-save records: [`benchmark_seed762517225.json`](benchmark_seed762517225.json) and
  [`benchmark_seed507012855.json`](benchmark_seed507012855.json).
- Static snapshot has no simulation step size. These numbers do not include world stepping,
  CFD advancement, save loading, or a proposed LFPM solve.
- Save SHA-1 values were checked against `bin/b2_saves.py list --json` and rehashed from the
  local save files before loading.
