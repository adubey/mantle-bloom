# Climate, ice and sea level (#1227)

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
