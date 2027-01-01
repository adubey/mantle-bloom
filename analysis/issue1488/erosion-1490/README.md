# Effect of the erosion update on seed 982386171

## Comparison plan

Use the [historical basin budget](../README.md) as context. The newer
polar-ice changes affect this world, so isolate [#1490](https://github.com/adubey/mantle-bloom/pull/1490)
by comparing its first parent `bfce3cc6` to the merged model `f631d80a`.
Repeat the paired erosion test under both tuned and original rifts.
The later slab-scorer change leaves the application and Rust code identical.

Use the original density-4, 85.06 Myr save for every arm, SHA-256
`2826283850b1be9288c13eb7aaba49ab22454fd75c71e12410c1f24ed4114409`.
Apply the recorded candidate and control rift settings explicitly.
Use ocean deposition and coastal leveling 1, ocean and glacier erosion 2,
all other settings as saved. Run 2,000 full 10 kyr steps per arm to
105.06 Myr. Keep the original waterline for capacity diagnostics only.

The primary outcome is the difference in lost space below 1 km in
million km³ and as a percent of the pre-merge loss. Expect a large
reduction in gross submarine and coastal erosion, but a smaller change
in net capacity loss (under 10%) given the published short run. Flag
a reduction of at least 10% as material on this seed, and report
direction and magnitude for each rift law, both 10 Myr halves and the
full water column. Compare the old and new sediment, volcanic and plate
contributions and measure the live deep sediment flux separately.
Report land, sea level and turnover as secondary outcomes. The prior
1 Myr blocks varied by several million km³. No independent seeds enter
this comparison. A difference near the cutoff is descriptive only.

Require cumulative phase closure within 0.01 km³, verify saved capacities
against independently loaded checkpoints and reconcile births and deaths.
Check the new erosion diagnostics against reconstructed rates and the
published short window. Keep raw outputs private.
