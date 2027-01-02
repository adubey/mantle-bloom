# A free run from reconstructed Pangaea

## Test fixed before stepping

Compare the Merdith et al. v1.2.4 reconstruction at 200 Ma against the
[original sketch experiment](pangaea.md). Use seed 6, density 1, 0.5× contact
drag, rift lines and 200 one-million-year steps without climate updates.
Keep the original 100,000 equal-area points, 10 Myr sampling, fixed geographic
frame and Natural Earth target. The primary result is land intersection over
union at 200 Myr. Report the best sampled map separately and also compare
with this run's own starting score. A five-point improvement over the old
14.74% endpoint is a useful signal. The corrected starting land and plate
map could improve the endpoint by several points, but there is no guarantee
that the free motion will preserve the improvement. Sample uncertainty should
be below one point. One resolution and seed cannot establish trajectory
uncertainty.

Apply the 200 Ma rotation of each site's present static polygon to place
the same 15 tracers. Follow simulated plates only from that point. Measure
the northern and southern Atlantic pairs against today's distances, and
mean great-circle error across the sites. The starting coastlines already
use reconstructed modern outlines. Keep the modern scoring data separate
from the simulation. Do not fit flow, force plate rotations, or adjust
the reconstruction during the run.
