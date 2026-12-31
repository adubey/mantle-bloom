# Polar ice on ETOPO Earth (#1485)

## Preregistration

Compare detached control `3a1a4802` with the issue branch. Build NOAA ETOPO 2022
60″ seed 1, node and climate density 4, Earth composition at 400 ppm with no
ice ages. Use identical bed, geography, orbit and climate settings in both arms.
Advance only water on the fixed bed with normal shoreline updates, 100 and 250
year chunks and matching glacier step ceilings, damped climate refreshed each
1,000 years. Require ≤1% change and swing in both lake and glacier stores over
1,000 years (`settle.is_settled`, limit 30 kyr). Measure initialization, first
chunk, settlement and another 1,000 years at the same cadence. Report failures
and regional drift. Use input-matched diagnostic climates without feeding them
back. Probe the supplied seed 535129001 at 12.71 Myr and live generated seed 42.

* Charge one open-water cooling requirement per orbit, 120 days × positive
  transported SST excess above −1.8 °C, against unadvected atmospheric freezing
  degree-days. Compare cooling alone with an ocean-moderated summer if missing
  thaw dominates. Expect a several-million km² contraction in winter extent
  and smaller perennial contraction. Warming cannot increase ice. Compare
  perennial, half-year and any-season area in each hemisphere against #548 ERA5
  1990–2019 (15% concentration, both coastal treatments), allowing 15% beyond
  the nearest bound. Show native and shared ocean masks without grounded ice
  and observed shelves, and compare seasonal extremes with the Sea Ice Index.
* Separate import, seeding, zero-time reshaping and calving, precipitation,
  summer and basal melt, redistribution and shelf rejection. Expect preserving
  imported columns and correcting atmospheric forcing to retain at least
  1 million km³ more physical ice in the two sheets combined at settlement.
  Compare Greenland and Antarctica separately with BedMachine (grounded area
  ±20%, physical volume ±25%), and remaining area with RGI7 excluding regions
  05 and 19 (±35%). Use cell accounting area × fractional cover for area,
  mean depth × area for volume. Exclude floating shelves and lake ice.
* Preserve #1451 (no connected-ocean ice deeper than 500 m at solve closure),
  normalized ice and glacier-water ledger errors ≤1e−10 and the sea-level
  solver tolerance. Check generated-world water stores and old saves.

At fixed forcing expect numerical scatter below 0.1% for the same deterministic
inputs. Treat smaller differences as inconclusive pending replication. Report
interval spread separately from run noise and coastal mask sensitivity. Investigate
reversals and document every missed observational aim.
