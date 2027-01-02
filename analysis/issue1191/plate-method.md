# Plate comparison protocol

Fixed before scoring Mantle-Bloom for [#1191](https://github.com/adubey/mantle-bloom/issues/1191).
This is a report-only test of [principle 9](../../docs/design-principles.md#9-verify-the-implementation-validate-the-model-and-show-uncertainty).
Keep model parameters and RFC gates unchanged.

## Reference checks

Sample the same 20,000 Fibonacci points at 0, 50, 100, 150, 200, 250, 500, 750 and 950 Ma.
Compare Merdith v1.2.4 and Müller v1.3 on their shared age range. At each slice take
the preceding 5 Myr of motion ending at that age, using a 6,371 km sphere. This avoids
shorter stages than Merdith's Pacific rotation spacing. Resolve rigid topologies.
Report valid area and exclude unassigned points. Flag coverage below 99%.
At 0 Ma also compare the two vector fields over their common valid area.

* Remove the best fitting rigid spin by least squares on unit positions, as in
  [#958](../issue958/earth-plate-speed.json). Report mean and RMS speed in cm/yr.
  Group sample area by rotation ID. Count plates covering at least 0.1% of the
  sphere (20 points) and report their median and largest area shares. Include
  smaller plates in velocities.
* Sample shared boundaries every 20 km, weight by represented length, count once.
  Report subduction by feature type as in [#995](../issue995/earth-boundary-shares.json).
  Separately use [#998](../issue998/earth-reference.json) for the three motion classes.
  Sliding means absolute normal speed below half the relative speed. Otherwise
  positive closing means converging and the rest diverging. Exclude points missing
  either velocity and report their length.
* At 0 Ma flag differences from PB2002 above 0.5 cm/yr for either speed or 5 percentage
  points for any length share. These are screening tolerances (about 13% of Earth's
  mean speed and one twentieth of boundary length), not confidence intervals. Report
  failed checks alongside successes. Keep old slices separate, with no interpolation
  of missing history and no inference of assembly periods from these sparse dates.

## Can seeded slabs recover Earth's motion?

Use the unstepped ETOPO v2 save (seed 1, density 4) with unchanged plate geometry.
Compare three instantaneous solves against Merdith at 0 Ma. Use the saved Earth
settings with fitted flow for context. For a matched control and experiment use
the Stage 3 generation settings with fitted mantle flow zeroed, first with empty
slab stores and then with trench seeds. Retain the other forces in both solves.
Check the slab volume ledger and require nonempty seeds in the experiment.

Choose only oceanic candidates within 200 km of a trench sample with known
polarity whose overriding direction agrees within 60 degrees. This allowance
accommodates different boundary meshes and excludes reversed polarity. Supply
zero initial rotations to the seeder. Use the existing 66 Myr median age for
every accepted front and the model's 5 cm/yr backfill. Never use reference
velocities for selection. Report both seeded model length and the fraction
of oriented reference length within 200 km of an accepted midpoint.

Assign points to their nearest model node. Remove net spin separately on the same
points. Primary error is RMS **vector difference** in cm/yr. Also report mean and RMS
speed and the area fraction within 30 degrees of the reference direction where
reference speed is at least 1 cm/yr (stationary predictions miss). A useful signal
would cut vector error by at least 10% against the empty control. To call it a
recovery also require error no larger than the two reconstructions' gap and mean
speed within 0.5 cm/yr of PB2002. This screens one initial condition, without
testing long-term stability or independence of the two published reconstructions.

## Applying this test to the released v3 file

Before measuring the Earth solves, fix the seeded input to the actual
[ETOPO v3 build](https://github.com/adubey/mantle-bloom/blob/d49a4613/analysis/issue1317/README.md)
(`etopo-7566cadeea264789`). Read its stored contacts and slabs directly.
That build used tessellated shared trench arcs, so reselecting fronts from the
velocity sampler's uniform boundary points could test a different world.
Measure midpoint coverage against the build's own oriented arcs. Use the
matching v2 parent for the saved and empty controls. Keep all thresholds above.

To distinguish speed and direction, also report mean absolute speed error,
median angular error, and the share pointing more than 90° away on the same
direction mask. Omit zero predictions from the angular median only. Give a
regional breakdown using the 16 shipped present-day plate polygons, keeping
the global spin correction. As an additional modern reference, use the
corresponding NNR-MORVEL56 angular velocities on assigned points only,
removing spin from both fields on that common subset. These descriptive
measures do not change the primary test.

## Follow-up calibration with mantle flow

After seeing the original three solves, keep the v3 score fixed. First
reactivate the v2 centres at their original strengths on v3. Then refit
their signed strengths at fixed positions and widths. Measure the change
in solved velocity from each centre acting separately on v3 and fit their
linear combination to the Merdith vector residual. Limit strengths to
the Earth builder's cap. Minimize mean squared vector error plus the mean
squared fraction of that cap times (1 cm/yr)² to discourage large opposing
flows. Run the full solver on the combined field because contact forces
can change. Keep a separate save only if speed MAE and vector RMSE fall
and the share within 30° rises relative to unmodified v3. Check again on
reload. These are in-sample scores. No plate rotations are prescribed.
