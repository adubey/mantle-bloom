# Issue #1038 — Rust follow-up evidence index

This page gathers the profile and benchmark evidence for the Rust follow-up work tracked by
[#1038](https://github.com/adubey/mantle-bloom/issues/1038). The implementation reports
remain with their bounded workstreams; this index records where each acceptance area is
measured.

## Stepping profiles

- **Post-#1037 baseline, young and mature worlds:** [#1046 report](../issue1046/README.md#before--after-phase-profiles), including the mature-world cProfile breakdown and the sequencing rationale for the Track C ports.
- **Track C mature-world before/after:** [#1046 report](../issue1046/README.md#track-c-mature-world-before-and-after). The matched uninstrumented profile compares the 67.9 Myr save at `2c9ebffa` with the final Track C code at `f84fa47e`; it reports non-march time, total step time and peak RSS. The report notes that other merged changes are included in this comparison.

## Rendering profiles

- **`combined`, `biome`, and `elevation` renders, plus pipelined animations:** [#1039 report](../issue1039/README.md#single-frame-render-performance-2200x1222-seed0). It records single-frame timings and peak RSS at densities 1 and 4; the animation section records sequential and pipelined performance.
- **Renderer design and parity:** [PR #1044](https://github.com/adubey/mantle-bloom/pull/1044), which implemented the bounded render thread pool, flat-array snapshot, Python fallback, and alpha/RGB parity coverage.

## Track C sequence

The issue #1046 report records the post-#1044 baseline ordering and explains the actual landing order. The shared spatial index (step 5) preceded the climate kernels (step 4) because it was independently ready and provided the foundation for the fault kernels; the climate work did not block it.
