# How close can the Pangaea preset get to Earth?

## Test fixed before running

Use the [built-in sketch and seed 6](../../frontend/src/premadeWorlds.ts)
with 2,000 sites, automatic plate count, density 1, rift-line splitting
and generated slab seeds. Advance the plates for 200 one-million-year
steps with climate updates disabled. Compare the same starting world
with background flow off (preset), on (stored strengths), and fitted
once to move interior landmarks toward their modern positions over
200 Myr. Keep the same centre locations and widths. Do not correct
plate positions or refit velocities during the run.

Every 10 Myr, sample 100,000 equal-area points and compare above-sea-level
land against the bundled Natural Earth mask in fixed geographic coordinates.
Primary score is land intersection divided by union (IoU). Also show the
fraction of today's land recovered, simulated land fraction, and distances
between interior tracers across the Atlantic. Report the end and best sampled
time separately. Count a gain of at least five percentage points over the
starting IoU as clear progress in this screen. We expect smaller changes
in the unaided run because the starting map already places Eurasia and
Africa at their modern coordinates. This is a descriptive single-seed
comparison. Sampling noise should be below a point, but mesh and trajectory
sensitivity could be larger. There is no historical date attached to the sketch.
