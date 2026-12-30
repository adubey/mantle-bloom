# Staged Rust lake settling (#1474)

## Plan before replay

Use the [#1473 control](https://github.com/adubey/mantle-bloom/pull/1473) at
`5848122f` in its own detached tree. The issue branch starts at `797411b8`
with that dependency merged. The intervening change concerns plume displays.
Compare three cumulative stages against that same control.

1. Determine active bodies and stable spill order with a solve-local indexed forest.
2. Advance storage, evaporation, sublimation and overflow per body in Rust.
3. Settle a whole slice in Rust including transfer passes, cycle handling and events.

Principle 2 favors sharing fixed work. Principles 3 and 6 require identical
slice lengths, intermediate events, ordered transfers and water ledger. Keep
the temperature loop, stopping criteria and public lake results unchanged.
The forest and forcing are fixed for one solve. Depth in metres, provisional
losses in m³, pending transfers, spilling state and diagnostics change in
the existing member and routing order. Check cancellation on each flush pass.
No cache survives the solve or enters a save.

Use the [same controls and save](../issue1422/README.md) and release builds,
PYTHONHASHSEED=0. Measure five seed 0 steps after warm-up and two 10,000-year
steps from seed 628977350 at 226.7 Myr. Run each arm twice in fresh processes,
reversing the order. Estimate 2–5% noise from #1422. Expect 15–30% less lake
time from stage 1, 30–50% cumulatively from stage 2 and 50–75% from stage 3.
Require exact agreement on every audited solve, a mean lake time improvement
over #1473 exceeding 5% and both arms' relative ranges, and no step regression
beyond noise. Report process peak RSS. Investigate any mismatch before advancing.
