# How the single-layer LFPM makes a rain shadow

The model moves vapor and cloud water over the sphere. Ocean and freshwater
evaporation supply vapor. Local conversion moves water between vapor and cloud.
Cloud fallout produces rain. A mountain reduces the cloud-to-vapor equilibrium
factor, so a larger fraction of a given vapor supply rains out on high terrain.
That loss can leave less vapor for the lee. Farther downstream, rainfall can
recover if the air encounters another moisture source, such as ocean.

## Equations and units

Let V and C be the vapor and cloud water columns in kg/m². Let T(X) denote
the flux divergence from advection and diffusion of column X in kg/m²/s. The
steady cloud balance is

$$
T(C) = \frac{V-\beta C}{\tau_c} - \frac{C}{\tau_f}.
$$

Here tau_c is the condensation time, tau_f is the fallout time, and beta is the
dimensionless equilibrium ratio of vapor to cloud. The surface rainfall after
vegetation recycling is

$$
P_{\rm eff}=(1-\epsilon)\frac{C}{\tau_f}
=\frac{1-\epsilon}{\tau_c+\beta\tau_f}\,[V-\tau_cT(C)],
$$

where epsilon is the recycling fraction. The atmospheric budget for both
columns together is T(V+C) = E - P_eff. In the prototype the prescribed wet
surface fraction multiplies a saturation deficit and bulk exchange rate to give
E. That source is available on either side of a ridge if there is water there.

Beta's terrain factor is max(beta_min, beta_0 exp(-H/H_0)), with H clipped at
zero. Atmospheric convergence and marine temperature anomalies further modify
the factor. The wind closure handles terrain blocking. Elevation serves as a
proxy for uplift in the condensation term.

For the evaluated single-layer parameters, beta_0 = 45, beta_min = 0.5,
H_0 = 700 m, tau_c = 2,200 s and tau_f = 2,500 s. Ignoring cloud transport,
recycling, and those extra beta factors gives the following local rates for
one kg/m² of available vapor. One kg/m² of precipitation is one mm of water.

| Terrain height | Terrain beta | tau_c + beta tau_f | Equivalent rain for 1 kg/m² vapor |
|---:|---:|---:|---:|
| 0 m | 45.00 | 31.9 h | 275 mm/yr |
| 1,000 m | 10.78 | 8.1 h | 1,082 mm/yr |
| 2,000 m | 2.58 | 2.4 h | 3,644 mm/yr |
| 3,000 m | 0.62 | 1.0 h | 8,419 mm/yr |

These rates illustrate local sensitivity at fixed vapor. In the steady
simulation, vapor responds to the increased rainout. A mountain with little
incoming vapor can have a high conversion rate and little actual rain.

## Which terms matter on generated mountains?

The test uses the original three tuning worlds and corrected winds. A
**transect** is a line crossing an eligible crest along the prevailing wind.
We sample it at 225, 450, and 675 km on either side. In the paired control,
the terrain seen by condensation is capped at 700 m while winds, evaporation
inputs, and recycling are held fixed. The rain redistribution to the fine
grid also responds to the cap, and its contribution is recorded separately.

Write P_eff = G X, where G = (1-epsilon)/(tau_c+beta tau_f) and
X = V - tau_c T(C). A bar denotes the average of the ridge and cap runs, and
delta means ridge minus cap. The exact product identity is

$$
\Delta P_{\rm eff}=\overline X\,\Delta G
+\overline G\,\Delta V
-\tau_c\overline G\,\Delta T(C).
$$

The table shows the average contribution of each term to the **change in
windward-minus-lee rainfall** caused by the ridge. It uses the density-4
transects with at least 1 kg/m² of upwind vapor in the cap control. Each value
is in mm/yr. Means add across columns, while the median reports the typical
transect and can differ sharply from the mean.

| Seed | Conversion | Vapor response | Cloud transport | Rain transfer to fine grid | Mean total | Median total |
|---:|---:|---:|---:|---:|---:|---:|
| 507012855 | +3,133 | −2,075 | −2 | +123 | +1,179 | +619 |
| 762517225 | +411 | −125 | +1 | +21 | +308 | +12 |
| 910211954 | +1,481 | −497 | −25 | +9 | +967 | +312 |

Local conversion works. Vapor depletion offsets some of its contribution.
Cloud transport and conservative redistribution are small relative to those
two terms in these tests. The 762517225 response is highly skewed. A minority
of transects show large terrain effects while the typical moist transect
shows little contrast attributable to terrain. The median terrain contribution
on drier density-4 transects is 0–12 mm/yr across the three worlds.

### Ocean water refills the lee

On 762517225 at density 4, 97 of 175 moist transects have ocean among the three
lee samples. Mean vapor on the ridge run rises from 3.5 kg/m² at 225 km
downwind to 6.9 kg/m² at 900 km. On 507012855 at the same distances,
it rises from 0.9 to 2.0 kg/m².

The flux solver is linear once evaporation is fixed at its realized value.
Solving with only the sampled lee ocean source measures that source's share
of the original rain. The selected cells include ocean sampled on the lee
side and exclude cells also sampled upwind by the moist group. In the weak
world at density 4, those cells contribute about 356 mm/yr on average to
the affected transects' lee rainfall. Subtracting their contribution moves
the median windward-minus-lee contrast on that subset from −73 to +82 mm/yr.
This isolates supply in the solved state and does not recompute the bulk
evaporation feedback.

Requiring all six sampling points to be on land still gives 62.2%
windward-wetter and only +0.86 mm/yr median contrast on the weak world.
The coarse solution's moisture cell scale is about 102 km. Using the full
51 km wind grid gives 67.1% and +1.09 mm/yr on the land-only subset, and the
overall median remains near zero. The weak result persists under that
resolution control. At a representative 10 m/s, a cloud travels about
25 km in one fallout time, well below either of those cell spacings, so the
control still leaves finer transport behavior unresolved.

The actionable distinction is between conversion, supply, and the score.
For these cases lowering beta alone is unlikely to solve the problem.
A reference experiment for explicit, wind-aligned ascent would test a
different conversion closure. A terrain-fidelity score can also report land
slopes separately from ocean recovery and compare against the matched
condensation control. The current G3 score and thresholds remain the basis
of gate evaluation.

The matched-attribution identity reconstructs rain to within 5.1e-11 mm/yr
on the six standard cases and 6.3e-10 mm/yr on the finer control. The worst
isolated lee source ledger discrepancy on the finer control is 2.67e-10,
within its S3 tolerance. The runs use stationary generation snapshots.

## Reproduction

```bash
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
backend/.venv/bin/python bin/debug/rfc0022_g3_mountain_terms.py \
  --out analysis/issue1093/mountain-terms.json
backend/.venv/bin/python bin/debug/rfc0022_g3_mountain_terms.py \
  --fine-moisture-seed 762517225 --out analysis/issue1093/mountain-terms-fine.json
```

[Standard cases and profiles](mountain-terms.json) · [Finer moisture control](mountain-terms-fine.json)
