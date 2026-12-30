# Lake storage and spill costs (#1422)

## Plan before measurement

Compare detached main at `6f8233f1` with solve-local reuse and a fused Rust
pass over the cells of each body. Principle 2 calls for sharing repeated work.
Principles 3 and 6 require unchanged slice and transfer order and water accounts.

Use the [reference workload](../../docs/profiling.md) with seed 0, one warm-up
and five 10,000-year steps including two renders outside each step timer.
Also reload seed 628977350 at 226.7 Myr and measure two 10,000-year steps with
50-year lake slices. Verify that the mature run exercises many lake bodies.
The input `mantle-bloom-seed628977350-226700000y.bloom` has SHA-256
`e5acdb30a642b1c6d3cccc1480874acf807a16ff0b5258ef9958ee6e89af2303`.

Use fresh processes with PYTHONHASHSEED=0, matching controls and release builds.
Run two pairs per world, reversing order. Expect 20–35% less time in lake solves
and about 5–8% less step time on seed 0. Expect a few percent timing noise.
Require the mean lake time reduction to exceed 5% and both arms' relative
ranges on both worlds, with no step regression outside spread. Report peak RSS.
Use separate instrumented runs for call counts and exact comparison of lake
outputs, levels, ledgers, ordered transfers and events at each solve.
Any discrepancy blocks adoption.
