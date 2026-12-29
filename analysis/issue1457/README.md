# Isolating jam drag by plate pair

## Comparison recorded before replay

The three-plate test in `test_torque.py` shows the east neighbor towing a plate through
its west-side jam. With only the east neighbor moving at 4 cm/yr about the z axis, the
fastest occupied node moves at 1.241 cm/yr on `934a74e0` and zero on `9c6e0916`.
When the jammed west neighbor alone moves, those rates are 2.483 and 3.599 cm/yr.
With both neighbors moving they are 3.723 and 3.599. This is a transfer check,
with identical stationary input geometry and the pin velocities applied in the solve.

Does this explain the earliest extreme opening event in #494? Use seed 580014012
at density 1, 94 steps of 1 Myr, climate and erosion disabled. The previous
fastest-node observation occurred at step 93 on plate 8. Run detached `934a74e0`
first and `9c6e0916` second with the same observer. Compare the maximum over
all occupied nodes across the interval and report any change in the identity or
timing of the event, angular diagnostic, convergence and residual. Verify the control
reproduces 56.628814878 cm/yr within 1e-6. No expected stochastic spread for matching
inputs. Require convergence and normalized torque residual below 1e-8.

Expect little direct effect on this oceanic opening. A reduction greater than 20%
would warrant investigating how the intervention changed the trajectory. Compare
the same frozen geometry before interpreting any change as a direct mechanism.
A changed or missing plate ID at step 93 does not establish a fix. A single seed
and timestep cannot establish model validation or timestep robustness.
