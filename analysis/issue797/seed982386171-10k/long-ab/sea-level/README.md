# Sea level and land exposure on seed 982386171

## Plan before replay

Use the [paired trial](../README.md) and the same 100 equally weighted
10 kyr steps per first and last window (steps 1–100 and 1901–2000).
Replay each window from the original or its exact step-1900 checkpoint.
Require agreement with the recorded year, plate count, level, grid fraction
and corrected land area. If reloading changes the path, rerun continuously
from the fork to recover that window.

For each matched pair, measure overlap-corrected area on both terrains
at both water levels. Average the effects of changing level on the two
terrains, then assign the remaining difference to surface change at fixed
level. Report both orders to reveal shoreline sensitivity. Expect a
negative contribution exceeding half of net loss. Require reconstruction
within 0.01 km². Compare this result with grid classification using each
snapshot's frozen lake and connectivity masks. This is an instantaneous
exposure calculation. It cannot predict how erosion, climate and deposition
would evolve in a simulation with a fixed ocean level.

Check whether the recorded rise accompanies a decrease in connected
liquid capacity at the earlier level, or a release of stored water from
glaciers, lakes and rivers. Compare the two volume changes at the earlier
level with their sum, the volume needed to reach the later level on the
later terrain. Check for inventory changes, residuals and partial fills.
Expect capacity change to dominate. Treat the two time windows as paired
measurements on a single world, with no independent seed replication.
