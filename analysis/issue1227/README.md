# Climate, ice and sea level (#1227)

**Use the existing CO₂ control on two copies of a freshly settled Earth.** In the
100-year experiment, doubling CO₂ left the ocean 0.50 m higher than the reference
after 1,000 model years. A different interval gave 0.66 m. Ask students which
ocean ends higher and where the water came from. The magnitude and rate are too
sensitive to teach as predictions for Earth.

| Metric (units) | Control (400 ppm @ 7efa8734) | Experiment (800 ppm @ 7efa8734) | Δ | Variability / noise | Gate / target | Status |
|---|---:|---:|---:|---|---|---|
| Freshly settled, sea movement in 10 × 100 yr (m) | +0.020 | +0.521 | +0.501 | +0.663 at 250 yr | ≥+0.10 both | PASS |
| Same, agreement of gap (m) | 0.663 at 250 yr | 0.501 at 100 yr | −0.162 | 24.5% | ≤0.133 | FAIL |
| Original, sea movement in 4 × 250 yr (m) | +18.807 | +20.460 | +1.652 | +2.567 at 100 yr | ≥+0.10 both | PASS |
| Original, agreement of gap (m) | 1.652 at 250 yr | 2.567 at 100 yr | +0.914 | 55.3% | ≤0.330 | FAIL |
| Older settled, sea movement in 4 × 250 yr (m) | −1.365 | −0.052 | +1.313 | +1.247 at 100 yr | ≥+0.10 both | PASS |
| Older settled, agreement of gap (m) | 1.313 at 250 yr | 1.247 at 100 yr | −0.067 | 5.1% | ≤0.263 | PASS |

All differences use unrounded endpoints. Agreement compares the *800 minus 400*
gap at the two intervals. This changes both the hydrology interval and the
glacier substep. It does not isolate an error in either solver.

## What students could see

The [standard settlement](../../backend/app/hydroclimate/settle.py) took 4,100 model
years (58.5 s). Lakes changed by 0.38% and ice by 0.60% over its final millennium.
The new opening is +20.30336 m relative to the save's datum. Students should see a
common zero there. This is the model's version of Earth. For example, it retains
only 12.69 of the original 21.76 million km³ of glacier water equivalent.

| Starting state | Interval (yr) | 400 ppm movement (m) | 200 minus 400 (m) | 800 minus 400 (m) |
|---|---:|---:|---:|---:|
| Original | 250 | +18.807 | −1.251 | +1.652 |
| Original | 100 | +19.921 | — | +2.567 |
| Earlier settled build | 250 | −1.365 | −1.603 | +1.313 |
| Earlier settled build | 100 | −1.327 | — | +1.247 |
| Current settlement | 250 | −0.457 | −1.320 | +0.663 |
| Current settlement | 100 | +0.020 | −1.603 | +0.501 |

All columns are at year 1,000. Dashes mark unrun cases. Both settlement comparisons
pass the planned halving of absolute control drift. Use the current 100-year cadence
because it matches preparation and leaves much less drift. The cooling gap also misses
the magnitude test (21.4% difference versus 20% allowed).

On that input the global diagnostic reads 17.62, 18.76 and 19.88 °C at 200, 400 and
800 ppm. Doubling produces a +1.13 °C change. The gap is already +0.21 m at year
100, +0.47 m at year 500 and +0.69 m at year 800, then narrows. Show the actual
checkpoints. There is no constant rise rate.

At year 1,000 the warm world has 195,736 km³ less water in glaciers, 785 km³ more
in other counted stores and 194,951 km³ more liquid ocean than the reference.
The Greenland box holds 110,894 km³ less, while the Antarctic region holds **644 km³
more**. At 250-year intervals the Antarctic difference is instead −81,282 km³.
Teach the global comparison. Do not promise that every region loses ice.

## Checks and decision on model work

- **Water accounting (principle 6).** All 21 completed scenarios kept the saved
  inventory. Worst water error was 0.00268 m equivalent and worst relative ice
  residual was 2.70 × 10⁻¹⁶ or less. Only +6 °C touched the glacier depth guard
  (one node, zero shed at recorded precision). Some lakes reached the 1,800 m
  guard with overflow routed. A HEALPix neighbour warning appeared during climate
  solves. The aggregate checks do not verify every route or grid cell.
- **Routing.** The original runs logged unresolved glacier drainage. On the new
  settlement the guided pair had zero unresolved drainage at both intervals.
  The 200 ppm case logged 13,098 km³ over ten intervals or 15,104 km³ over four.
  These are source volumes with no route to the margin, not measured inventory
  losses. Withhold that stop from a route-based explanation. Before exposing it,
  qualify the routing or keep free exploration to the clean pair and recorded times.
- **Cadence (principles 3 and 9).** Direction is robust here. Quantitative claims
  need a separate investigation of interval sensitivity. Hold the outer hydrology
  interval fixed while varying glacier substeps, then reverse the comparison.
  Track storage, calving, surface melt and drainage separately. One seed and mesh
  establish neither generality nor a solver defect.
- **Hosting (principle 2).** The four-interval runs took 12.1–13.6 s each and ten
  intervals took 17.3–19.3 s, including load, climate and accounting. Peak RSS was
  768–1,070 MiB. Other work overlapped the series. These are sizing observations,
  not speed comparisons. Prepare scenarios offline.
- **Scope (principle 1).** No new forcing or RFC is needed for a comparative lesson.
  Keep the signed offset diagnostic-only. Adding a second live temperature control
  would require a separate RFC on interactions with radiation, seasons, ocean
  temperature, ice ages and cached climate, with zero-change compatibility. It would
  not resolve the starting-state or cadence effects. Thermal expansion would benefit
  a total sea-level lesson but needs ocean heat storage and a separate science proposal.
  Do not tune glacier physics to the ice-age number.

## Why the original control needs revisiting

[Issue #1227](https://github.com/adubey/mantle-bloom/issues/1227) predates the [composition control](https://github.com/adubey/mantle-bloom/issues/1286)
and [hydrostatic atmosphere](https://github.com/adubey/mantle-bloom/issues/1287).
Students can now set a concentration. [planet.effective_atmosphere](../../backend/app/planet.py)
derives pressure and grey optical depth from the chosen CO₂ and background pressure. The
temperature calculation scales calibrated land and ocean baselines in kelvin by a fourth-root
factor. Pressure also affects seasonal damping, winds and moisture. Climate, precipitation,
glacier balance and the shoreline are computed. CO₂ is prescribed. There is no carbon cycle
or transient coupled atmosphere and deep-ocean heat budget here.

For comparison only, the probe replaces [ice_age_cooling_c](../../backend/app/hydroclimate/climate.py)
in memory with the negative of each requested shift before the climate solve. This changes
both baselines before transport. It leaves solar input and all greenhouse parameters alone.
The composition experiments use zero shift and 1.0128447 bar background pressure. The
reported temperature is the cosine-latitude-weighted annual air diagnostic, which uses
surface water temperature over the ocean. This field differs from the temperature on top of the ice.

## Original ETOPO save

The stored shoreline is 0 m. The current water solver puts the same inventory at +3.66082 m.
All movements below start at that solved level. The last column subtracts the movement of the
unchanged run at year 1,000. The student would get the wrong answer about cooling from
the sign of the movement alone.

| Input shift (°C) | 250 yr (m) | 500 yr (m) | 750 yr (m) | 1,000 yr (m) | vs unchanged (m) |
|---:|---:|---:|---:|---:|---:|
| −6 | −0.57 | +0.16 | +0.60 | +0.88 | −17.93 |
| −3 | +7.65 | +11.57 | +13.57 | +13.86 | −4.95 |
| 0 | +12.87 | +17.67 | +18.90 | +18.81 | 0 |
| +3 | +16.02 | +21.09 | +22.90 | +23.53 | +4.73 |
| +6 | +18.79 | +25.75 | +27.84 | +29.29 | +10.48 |

The unchanged world loses 9.76 million km³ of glacier water equivalent while other trapped
water grows by 0.97 million km³. Ice lost in the Antarctic region alone exceeds global net
loss because ice also grows elsewhere. The model starts with ice it cannot maintain and
lakes that are still filling. The previous [water investigation](../issue1220/README.md)
also found large adjustments. Closing a ledger does not establish a realistic ice sheet.

| Region | Opening | −6 °C | 0 °C | +3 °C | +6 °C |
|---|---:|---:|---:|---:|---:|
| Greenland box | 2.426 | 2.287 | 1.662 | 1.248 | 0.857 |
| South of 60° S | 18.585 | 11.659 | 8.012 | 7.691 | 6.710 |

These are million km³ of water held in glacier ice at the start and after 1,000 years.
The Greenland box (59–84° N, 74–11° W) includes some neighbouring ice. Both regions lose
more ice under warming. Global cumulative surface melt rises from 23.13 to 27.03 million km³
of physical ice between 0 and +6 °C. This includes new snow. Net regional changes can also
include changes in snowfall, calving and ice redistribution. They cannot identify individual
ice parcels or separate the two Antarctic sheets.

## Earth context and model limits

[Tierney et al.](https://www.nature.com/articles/s41586-020-2617-x) estimate 6.1 °C global
cooling at the Last Glacial Maximum. [Lambeck et al.](https://pmc.ncbi.nlm.nih.gov/articles/PMC4217469/)
reconstruct a low stand around 134 m below present near 21,000 years ago. The −6 °C result
above is a 1,000-year perturbation beginning on modern topography. It neither reproduces
that history nor measures equilibrium sensitivity. Approximate complete-loss sea-level
equivalents are [7.4 m for Greenland, 4.3 m for West Antarctica and 53.3 m for East Antarctica](https://www.antarcticglaciers.org/glaciers-and-climate/what-is-the-global-volume-of-land-ice-and-how-is-it-changing/).
Those figures describe whole ice sheets. The scenarios melt only part of each.

The probe includes seasonal melt, basal heat, plastic ice profiles, calving at flotation and
the ocean capacity occupied by marine ice. Thus dividing all ice lost by a fixed ocean area
does not reproduce the shoreline. Floating sea ice is diagnostic. The experiment holds the
bed fixed and excludes rebound, ocean-floor adjustment, erosion and moving plates. The full
planet has ice-load isostasy. Neither this experiment nor the sea-level solver adds thermal
expansion. The ice solver does not resolve surges, shelf buttressing or marine ice-cliff
failure. [IPCC AR6 chapter 9](https://www.ipcc.ch/report/ar6/wg1/downloads/report/IPCC_AR6_WGI_Chapter09.pdf#page=6)
explains why warming water and land ice both matter to real sea level. No local shoreline,
future dates, flood hazards or rates for Earth can be inferred here.

## Lesson draft

**One idea.** Water stored in grounded ice changes how much water is available to the ocean.
Use one signed comparison throughout. “Higher” always means *higher than the other run at
the same model year*. An increase in time is a different question.

1. **Meet the two worlds.** Start with identical copies of the model's settled Earth.
   “Water can spend thousands of years frozen on land. What happens to the ocean
   when the amount of ice changes?” Introduce CO₂ as a heat-trapping gas and explain
   parts per million as a count per million parts of air. Identify the reference as
   400 ppm in this model. Use the same sea-level scale and time axis on both runs.
2. **Predict.** “After 1,000 model years, will the ocean in the 800 ppm world be
   higher, lower or about the same as in the 400 ppm world?” Save one unscored choice.
3. **Experiment.** Move just one copy to 800 ppm. Reveal the computed temperature
   difference, then advance both copies together through the prepared times. Show the
   ice left on land and the sea position relative to the shared start. Give the two
   curves direct labels and keep the common zero visible.
4. **Observe and explain.** At year 1,000 show the prediction beside the computed
   difference and the change in frozen water relative to the control. Ask which
   world holds more water in ice and where else it can go. Show other land water
   separately. Explain why both worlds can move while the gap still answers the
   question. Use the actual values at each stop, including reversals.
5. **Explore and finish.** Compare 400 and 800 ppm at recorded times. Add 200 only after the drainage check. Keep the
   guided prediction and result intact. End with an on-screen card including the
   two scenarios, model year, units, limitations, engine revision and build date.
   No score, export or student record. Done and the idle timeout end the session.

## Reproduction

The engine is [7efa8734](https://github.com/adubey/mantle-bloom/commit/7efa8734d76f1fb868a5c3a88811b2305434bbbf).
The original and historical settled runs used probe `30d3a86f`. The matched settlement
runs use `7fd18075`, which also records unresolved drainage. Each save is seed 1,
node and climate density 4. The two existing saves and their hashes are listed in the
plans below. The historical settled file came from a different build (source hash
`44ccb178…` in #1220). A filename alone cannot pin a release dataset.

Run from the worktree root with its own backend environment. Check memory before
each run and wait for capacity. Each command reads a fresh save. Redirect each scenario's
standard output to a separate JSON file and keep warnings on standard error.

```bash
source backend/.venv/mantle-bloom-env.sh
raw="$(bin/b2_saves.py resolve earth-etopo2022.bloom)"
old="$(bin/b2_saves.py resolve earth-etopo2022-settled.bloom)"
shasum -a 256 "$raw" "$old"
out="$HOME/mantle-bloom-captures/issue1227"
mkdir -p "$out"
python3 bin/compute_budget.py check --run sim --gb 1.5
backend/.venv/bin/python bin/debug/probe_lesson_sea_level.py "$raw" --offset -6 --years 250
backend/.venv/bin/python bin/debug/probe_lesson_sea_level.py "$old" --ppm 800 --years 100

# For the matched experiment, start from the same raw save.
backend/.venv/bin/python bin/debug/settle_water_world.py --save "$raw" \
  --out "$out/current.bloom" --history "$out/history.json"
backend/.venv/bin/python bin/debug/probe_lesson_sea_level.py "$out/current.bloom" --ppm 400 --years 250
```

Run offsets 0, −6, −3, +3, +6 on the original only. For each input use 400, 800 and
200 ppm at 250 years and 400 and 800 ppm at 100 years. Also run 200 ppm at 100 years on the current settlement. Each interval enables
`simulate_glacier_march` with `glacier_step_years` equal to its duration, the default
`approx-pred-tight` preset and one actual substep. No held years. Reuse one newly
solved annual climate per scenario for the full millennium, as in the default settlement
refresh interval. The [probe](../../bin/debug/probe_lesson_sea_level.py) runs the
reservoir lesson's hydrology solve, commits water fields, carries basal heat via the
hydrology cache and updates sea level including partial fills. It does not advance the
geological clock. This is a prescribed climate experiment, with no subsequent feedback
from the changing ice to the atmosphere.

[Compact results](results.json) give absolute elevations at the end of each interval.
Subtract the recorded opening for raw movement or the same-index control for a paired
difference. Ice stocks use km³ of water equivalent, flux totals use km³ of solid ice,
and `other_km3` includes counted lakes, lake ice and river water. The ocean includes
the solver's partial fills. Regional and ocean stocks in each scenario are endpoints.
A common 360 million km² divisor expresses the water residual as an equivalent height.
The glacier residual is relative to opening volume plus accumulation. Errors use
unrounded data. The 0 °C and 400 ppm cases give the same original trajectory to printed
precision. This checks the two reference inputs only.

## Plans and amendments recorded before the corresponding runs

### Before running the diagnostic

On `7efa8734`, reload `earth-etopo2022.bloom` (SHA-256 `a707bbd6ab0f07d61fede1350f67f6723fffd6af18d2e5bf8b4b1dd8c49a25b7`, builder seed 1, verify on load) for each scenario. Hold bed, plates and orbit fixed. Solve climate once per scenario. March glaciers and hydrology for 4 × 250 years, updating sea level from the same water inventory after each interval. Compare 0, −6, −3, +3 and +6 °C at the existing ice-age temperature input (diagnostic only). Also compare composition mode at 200, 400 and 800 ppm CO₂ with Earth background pressure and no imposed shift. Test 100-year intervals to 1,000 years on the control and guided warming case. Check the starting ice by region, including Greenland and Antarctica.

Primary measure is sea level at 1,000 model years minus the unchanged run at the same time. Expect opposite signs under cooling and warming, order metres for the large offsets and tenths of a metre or more for a doubling. Report raw movement too. Treat ≥0.1 m in the expected direction as visible. Require that direction at both cadences and agreement within max(0.1 m, 20% of the 250-year signal) before teaching a magnitude. Expect deterministic noise below 0.01 m, repeat near the cutoff. Audit fixed inventory, liquid ocean plus trapped water (within 0.01 m over 360 million km²), ice ledger (relative residual ≤1e−6), depth guards, and non-glacier storage. Separate start-up adjustment from the forcing signal. Time each run for hosting feasibility. These are screening criteria for one lesson world, not Earth validation.

### Additional control before the runs

The [prepared lesson guidance](https://github.com/adubey/mantle-bloom/blob/7efa8734/docs/lessons.md#prepared-engine-scenarios) calls for a settled source. Compare the same 200/400/800 ppm experiment on `earth-etopo2022-settled.bloom` (seed 1 expected, SHA-256 `52e4c0c473c6d2a6aaa421fa87677c2e476fb628d17ac68fb1e99ad74cb6377a`, #1220). Also check the 400/800 pair at 100-year intervals. Same horizon, metrics, gates and controls. Expect the unchanged drift to shrink by at least half versus the raw save, and the warming difference to remain positive and visible. These are different builds of ETOPO Earth. This tests whether an existing lesson input is usable, without isolating the effect of settling alone.

### Opening water check

The raw save failed before the first climate run. At the stored 0 m shoreline the engine accounts for 3.69005 m less water (over the reference area) than its inventory. No trajectory was produced. Keep the stored water inventory. Re-solve the opening level once with the current eustasy solver, including partial fills, on both inputs before measuring change. Record the shift separately and apply the original closure tests from that consistent opening onward. This prevents treating a save adjustment as climate response.

### Matched starting state

The historical settled save still moves −1.37 m in the 250-year control. To separate model drift from changing the build, use the current engine's standard `settle_water_world.py` on the original seed-1 save above (100-year chunks, climate refreshed every 1,000 years, 1% ice and lake criteria, 30,000-year limit). If settled, repeat the historical settled comparison on that output with the same tests. Expect control drift under half the historical settled drift and a positive visible doubling response. Check unresolved glacier drainage as a separate caveat. No tuning or further settlement attempts if it fails.

### Cooling control at the lesson cadence

Before choosing free-exploration stops, complete the matched matrix with 200 ppm at 100-year intervals on the same newly settled seed-1 Earth (`15bbae3b…`). Expect sea level at least 0.1 m below 400 ppm at year 1,000, order 1 m. Use the same cadence and accounting tests. Report unresolved drainage separately, as the 250-year cooling case logged missing routes. Prefer clean scenarios for the guided experiment.
