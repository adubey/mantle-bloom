# Volcanic relief in deep basins on seed 982386171

## Measurement plan

Reproduce the tuned pair from the [erosion comparison](../erosion-1490/README.md)
on the same model revisions, first after #1490 and then before, starting
at 85.06 Myr and taking 2,000 steps of 10 kyr in each. Keep all model
parameters unchanged. The direct eruption phase removed 76.844 and
71.436 million km³ of deep capacity, respectively. Separate this flow
from plumes and magma transport.

As recorded on [PR #1507](https://github.com/adubey/mantle-bloom/pull/1507),
expect the 120 km aprons to account for more than half (roughly 60–80%)
of direct loss and oceanic hosts to account for most (>50%). Measure
vent and apron changes in order, with the original fixed waterline minus
1 km. Compare across both halves and the paired trajectories. The arms
share a seed. Their different plate histories do not give independent
replicates. Require the summed deep loss to match the archived phase
within 0.01 km³, verify the trajectory step by step and check the
continental material ledger.

Measure eruption counts, active exposure, relief and supporting crust,
source histories and the depth of the affected cells. Distinguish more
eruptions from more loss per eruption. Revisit uplifted cells after
10 kyr, 100 kyr and 1 Myr. Report same-cell retention separately from
the direct phase budget because cells can be removed, transferred or
reworked. No simulation change or alternate physics.
