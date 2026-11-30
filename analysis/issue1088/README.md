# RFC 0022 G2: HEALPix transport geometry

This checkpoint implements the geometry needed to test conservation (design principles 6 and 9). It does not implement moisture fluxes or pass G2. G1 diagnostic source and evidence are included from [PR #1086](https://github.com/adubey/mantle-bloom/pull/1086) at `8eb91727329319b03f2a60a053b679935537c34d`, based on `28fbb1facc85103777533959457ca36c8892e57d`; its report identifies all synthetic inputs, the ERA5 reference checksum, and reproduction commands. The G1 native 25.67 ms median excludes input preparation. No G3 held-out seed or world was used.

`app.healpix_faces.build_transport_faces` constructs one record per physical edge from HEALPix pixel boundaries rather than the eight-neighbor gradient graph, whose corner contacts are not faces. Nested pixel indices are ordered `cell_i < cell_j`; each cell has four edges. Edge length sums great-circle segments sampled along the curved pixel boundary (eight segments by default); midpoint normals use the sampled local tangent and point from `i` to `j`. Distances are great-circle distances between centers, not normal distances. An explicit convergence test compares edge lengths with finer sampling. Non-orthogonal diffusion accuracy, face-normal wind interpolation and integrated runtime remain G2 work; these geometry results do not establish them.

Reproduce topology and geometry tests with `PYTHONPATH=backend backend/.venv/bin/python -m pytest -n 0 backend/unit_tests/test_healpix_faces.py`. Run `backend/.venv/bin/python bin/debug/rfc0022_healpix_faces.py` to check the requested resolutions. At nside 32, 64 and 128, the builder produced 24,576, 98,304 and 393,216 unique shared edges respectively, four incident edges per cell and positive lengths. These counts follow from four edges per cell, each shared by two cells. The construction has not been optimized or timed against the full G2 budget.

Pinned G1 evidence SHA-256 (at `8eb91727`):

```text
e8e328e4e90336238c4a9603f39735bbc73c0d24faa91e61235262cfd96e0f0a  analysis/issue1085/README.md
33d9f1f2094835b1a79a49bbe39933088f765ed1ed265aa0bf046c8ba135978e  analysis/issue1085/healpix-g1-gamma100.json
6fb0ef3d0675731d5e33ce07ebf324fbfa3ccc3a4eec69fd848908ab98ffb4ca  analysis/issue1085/healpix-native-gamma100.json
4dfc0fbcf8226f91ee269ef3f4fb2009dcf1efcc8c359361861af249fe13d847  bin/debug/rfc0022_healpix_g1.py
df8c556fceb35d1e3ea56e12ad50b3d5f4a5ee1e48f33baa08e8975956c68570  bin/debug/rfc0022_healpix_native.py
```

The G1 report's proposed wind-to-latitude–longitude LFPM transfer describes the superseded design. [RFC revision #1089](https://github.com/adubey/mantle-bloom/pull/1089) selects same-grid HEALPix fluxes; compatibility remapping to existing external consumers remains to be designed and timed.


## Edge wind and small-grid LFPM reference

`face_normal_wind` reconstructs each G1 local east/north wind as a 3D tangent vector, parallel-transports both cell vectors along great circles to the common edge midpoint, averages them and projects onto the normal from `cell_i` to `cell_j`. It produces one signed speed per edge. Reverse orientation changes its sign. For analytic solid rotation and the tangent gradient of a Cartesian coordinate with axis `(0.3,-0.4,0.7) m/s`, `bin/debug/rfc0022_face_wind.py` measures edge-normal errors at all, polar (|latitude| >= 75°), and exceptional-cell edges. No seed or saved world is used. The compact [samples and metrics](face-wind.json) were produced with `backend/.venv/bin/python bin/debug/rfc0022_face_wind.py --out analysis/issue1088/face-wind.json`, one warmup and ten timed batches on the 16 GB host; immediately before the run the budget check reported 5.8 GB available, pressure 2, load 2.2, no recognized heavy runs.

| nside | Rotation RMS / max (m/s) | Rotation polar max (m/s) | Rotation exceptional max (m/s) | Gradient RMS / max (m/s) | Four-season projection median (s) |
|---:|---:|---:|---:|---:|---:|
| 32 | 0.000804 / 0.010615 | 0.009402 | 0.010580 | 0.0000749 / 0.000473 | 0.00772 |
| 64 | 0.000293 / 0.005345 | 0.004854 | 0.005317 | 0.0000192 / 0.000223 | 0.04161 |
| 128 | 0.000105 / 0.002682 | 0.002471 | 0.002665 | 0.00000489 / 0.000108 | 0.20430 |

Timing includes four sequential NumPy projection calls and their allocations and input validation, using the four G1 synthetic seasonal winds; it excludes grid and face construction and G1 wind generation. It is a diagnostic implementation rather than the intended native kernel. At nside 128 the median alone consumes about 69% of the 0.29765 s full-climate ceiling; native optimization and an integrated benchmark are required. The analytic tests demonstrate these two fields only, not conservative face fluxes or arbitrary wind accuracy. Exceptional-edge maxima decrease but remain larger than global RMS.

`app.hydroclimate.lfpm_reference` is a diagnostic SciPy sparse direct solve for the RFC's steady vapor/cloud equations. It assembles one upwind plus symmetric two-point diffusive flux per edge, coupled condensation, fallout and bounded recycling. It accepts a prescribed surface source and/or saturation-limited evaporation `k * max(W_sat-W_v, 0)` with a checked active set; it returns vapor, cloud, gross and effective precipitation, evaporation and ledger residual. The caller supplies face diffusivity and beta: physical beta, SST and surface-flux preparation remain later work. The finite-volume operator cancels shared edge transfers algebraically; two-point diffusion across non-orthogonal HEALPix edges remains an unverified approximation and must pass G2 analytic refinement. Neither solver positivity on arbitrary inputs nor coupled-world behavior is established by the small fixtures. `PYTHONPATH=backend backend/.venv/bin/python -m pytest -n 0 backend/unit_tests/test_lfpm_reference.py backend/unit_tests/test_healpix_faces.py` checks the uniform analytic equilibrium, nonuniform forcing, nonnegativity and ledger, zero source, active-set cutoff and analytic wind refinement.

## Rust solve and manufactured transport baseline

Run `backend/.venv/bin/python bin/debug/rfc0022_transport.py --out analysis/issue1088/transport.json` after `./bin/setup.sh --backend-only`. The probe uses a Cartesian coordinate tracer on the sphere, a tilted solid rotation for advection, and a separate smooth wet/dry fixture for a native one-season solve. No tuning or held-out worlds are used. The [compact output](transport.json) includes regional RMS and maximum errors, constant-field diffusion, solver iterations, ledger and state minima.

| nside | Diffusion global RMS | Diffusion exceptional max | Advection global RMS | Advection polar max | S1 ledger |
|---:|---:|---:|---:|---:|---:|
| 32 | 1.510 | 16.96 | 0.08173 | 4.110 | 8.77e-16 |
| 64 | 2.124 | 34.84 | 0.07508 | 8.181 | 2.39e-14 |
| 128 | 3.004 | 70.62 | 0.07139 | 16.326 | 3.35e-14 |

Errors are in unit-sphere coordinates. The diffusion oracle is minus the spherical Laplacian of a linear Cartesian coordinate, which equals twice the tracer on the unit sphere. The advection oracle is the dot product of the rotation wind and the tracer axis. Constant-field diffusion is zero to roundoff. The two-point diffusion operator **fails** the G2 refinement criterion even globally. The advection RMS decreases globally and stays nearly flat at the poles, where the maximum error grows. Single face-normal wind interpolation is insufficient evidence of divergence accuracy because the cell operator divides the flux residual by cell area.

Rust S1 uses block-preconditioned BiCGSTAB and a nested coarse warm start, with a true residual check, strict nonnegativity and a surface-to-effective-rain ledger gate. Small-grid tests compare terms and solutions with SciPy and force S3 with a one-iteration Krylov budget. The fallback uses block Gauss-Seidel in nested pixel order. In the smooth wet/dry fixture S1 converged at all three resolutions in 38, 67 and 139 Krylov iterations, respectively. Its single-season nside 128 solve took 0.709 s including Python coefficient packing. This isolated one-shot sample already exceeds the full pipeline ceiling. It serves as an initial baseline for optimization and ensemble timing. Spatial consistency still requires a replacement operator. Ridge, cold-land and integrated runtime gate fixtures remain open.

## Native projection and integrated timing baseline

`backend/.venv/bin/python bin/debug/rfc0022_face_wind.py --out analysis/issue1088/native-face-wind.json`
times the native projection with static weights cached. At nside 128, four seasons took
5.30 ms median versus 200.05 ms for NumPy in the same run. The maximum discrepancy was
`5.33e-15 m/s` and one-time weight construction took 78 ms. The [samples](native-face-wind.json)
use the same G1 synthetic seasonal inputs as the earlier diagnostic.

`backend/.venv/bin/python bin/debug/rfc0022_runtime.py --out analysis/issue1088/runtime.json`
times dynamic input preparation, native seasonal wind, directional wind remapping,
the existing ocean-current and temperature advection kernels, moisture input preparation,
face projection, parallel seasonal LFPM solves and conservative rain remapping. It uses
synthetic geography at density 4, a 360×720 current grid, one warmup and five samples per
mode. Static geometry, weights and terrain gradient are built once (1.50 s in this run).
The rain adapter estimates overlaps by equal-area quadrature and normalizes source
columns. The samples close the global remap ledger to `1.86e-16` or better. Local
remap accuracy and changing world inputs are separate from this timing fixture.

| Mode | Median (s) | Max sample (s) | Largest seasonal ledger residual |
|---|---:|---:|---:|
| Four-season S1, nside 128 | 1.562 | 1.581 | 2.78e-14 |
| S2a, nside 64 with conservative prolongation | 0.228 | 0.247 | 1.01e-14 |
| S2b, two solstices at nside 128 | 0.984 | 1.004 | 2.27e-14 |

The [timing output](runtime.json) includes every stage and sample. The host had 16 GB RAM,
5.4 GB available, pressure 2, load 4.5 and no recognized heavy runs before the benchmark.
Only S2a fits the timing budget on this provisional stencil. Its global rainfall mean
changes by about 0.006% and its land share increases by 0.016 percentage points versus
the fine four-season control in this timing fixture. Both the stencil and the localized
precipitation response need verification before selecting a fallback for G2.

## Synthetic ridge and cold land

`backend/.venv/bin/python bin/debug/rfc0022_ridge.py --out analysis/issue1088/ridge.json`
runs a 3.5 km coastal mountain plateau with either zonally repeating or finite meridional
height, flat controls, and cold polar land with and without temperature modulation of
beta. The [output](ridge.json) reports precipitation profiles, deficits, and ledger.

- At nside 128, both ridges give about 18% more windward rainfall than the flat control.
  The downstream plateau receives about 3.77 mm/yr and the lee slope about 0.10 mm/yr.
  The ridge solves reach S3 at this resolution and close their ledgers below `1e-8`.
- The finite-width wake weakens relative to the zonal case over the sampled downstream
  distances. The nominal analytic length for this broad ridge is 33,407 km. The fixture
  lacks a clean fetch at that length and cannot verify the wake-healing law.
- Across the two resolutions, the largest change in global mean rain is about 0.13% and
  the largest change in land rain share is about 0.045 percentage points in these fixtures.
  At nside 128, the cold-land temperature variant changes rainfall from 66.1 to 54.8 mm/yr.
  These are baseline targets to repeat on the accepted stencil, including S2a.

## Curved-edge reconstruction probe

`backend/.venv/bin/python bin/debug/rfc0022_multipoint.py --out analysis/issue1088/multipoint.json`
fits a quadratic in local tangent coordinates to cell values near each edge, integrates
the diffusive gradient or advective vector on sampled boundary segments, and applies
one equal and opposite transfer at each edge. With 16 segments, [global RMS](multipoint.json)
for the first diffusion harmonic decreases from `2.05e-4` to `2.38e-5`, the second from
`3.48e-3` to `4.11e-4`, and rotation advection from `1.67e-4` to `1.85e-5` between
nside 32 and 128. Polar and exceptional-cell maxima decrease as well. The fit can
produce signed transfers. The diagnostic does not establish discrete positivity.

**G2 disposition at this checkpoint**. The two-point stencil fails refinement. Continue
from the curved-edge candidate by checking positivity and ledger with a conservative flux
correction, exercising the corrected Rust solver, and measuring its cost. Repeat the
ridge and cold-land comparisons, including the coarse fallback, with a shorter finite
ridge and a wake test that separates along-wind depletion from lateral healing. Recheck
integrated timing and publish the combined gate result when the same candidate satisfies
accuracy, positivity, rainfall and runtime. No G3 held-out input has been used.
