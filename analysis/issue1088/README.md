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

**First transport checkpoint**. The two-point stencil fails refinement. Continue
from the curved-edge candidate by checking positivity and ledger with a conservative flux
correction, exercising the corrected Rust solver, and measuring its cost. Repeat the
ridge and cold-land comparisons, including the coarse fallback, with a shorter finite
ridge and a wake test that separates along-wind depletion from lateral healing. Recheck
integrated timing and publish the combined gate result when the same candidate satisfies
accuracy, positivity, rainfall and runtime. No G3 held-out input has been used.

## G2 gate review and disposition

**Gate result: failed on the tested candidates.** The experiments were static and used zero
G3 seeds. The accepted thresholds are unchanged. [The RFC](../../rfc/0022-annual-climate-wind-and-lfpm.md)
still requires one candidate to satisfy transport accuracy, positivity, precipitation response,
and integrated runtime.

| Check | Evidence | Disposition |
|---|---|---|
| Native solver and water accounting | S1 agrees with SciPy for calm edges, polar and exceptional cells, saturation, recycling and different vapor/cloud rates. Forced Krylov failure exercises S3. Native S1 closes below 1e-12 and tested S3 below 1e-8. | Pass on the solver fixtures |
| Original two-point diffusion | Global RMS increases from 1.510 to 3.004. Polar advection max increases from 4.110 to 16.326. | Fail |
| Positive dual diffusion and integrated face winds | Global analytic RMS decreases for two diffusion harmonics and tilted advection at each required resolution. Constant diffusion is zero. Shared face routing reproduces cell budgets within 8.53e-14 in dimensionless operator units. | Pass on global manufactured refinement |
| Windward rain, lee and plateau | Positive-dual S2a gives 18–23% windward enhancement versus flat controls. Both ridges have a drier downstream plateau and lee. | Observed on synthetic fixtures |
| Resolution and cold-land response | Across density 1 and 4, the largest global rainfall change on the positive dual fixtures is about 0.13% and the largest land-share change about 0.05 percentage points. S2a cold-land rain changes from 69.9 to 59.1 mm/yr with temperature modulation. | Pass on synthetic fixtures |
| Parabolic wake | The isolated 1,219 km healing mode gives 618 km with combined donor-cell advection and diffusion at nside 64, and 796 km at nside 128. Limited advection improves these to 1,101 and 1,204 km. The narrow finite ridge also shows a qualitative wake but its open-domain centerline deficit gives a different decay length. | Donor-cell fails the isolated mode match |
| Integrated budget | Positive-dual donor-cell S2a meets 0.29765 s. Full S1, S2b and the steadier high-resolution advection candidates exceed it. | No candidate passes both wake and runtime |

### Transport results

The positive candidate uses Delaunay cotangent diffusion weights on the same HEALPix centers,
HEALPix equal cell areas, and curved-face integration of the wind for upwind advection.
Diffusion links between non-edge-sharing centers compose two equal shared-face transfers
through an intermediate cell, whose gain and loss cancel. The Rust graph evaluates the
algebraically equivalent contracted balance. This distinction matters for the RFC's face
accounting. The wind reconstruction uses four sampled boundary segments and cached tangent
weights from the adjacent stencils. Diffusivity is averaged symmetrically between cell centers.

| nside | Diffusion degree 1 RMS | Diffusion degree 2 RMS | Advection RMS | Advection polar max | Advection exceptional max |
|---:|---:|---:|---:|---:|---:|
| 32 | 0.002384 | 0.002335 | 0.02479 | 0.2650 | 0.3240 |
| 64 | 0.001171 | 0.0007784 | 0.01722 | 0.2722 | 0.3198 |
| 128 | 0.0005807 | 0.0002657 | 0.01211 | 0.2764 | 0.3177 |

Polar advection RMS decreases, while its maximum remains about 0.27 and exceptional-subset RMS
remains about 0.127. These local errors remain relevant even as the equal-area global RMS drops.

The full quadratic reconstruction gives smaller errors but its signed solve produces
negative water. Capping a generic correction into positive donor rates kept the ledger
closed and left 2.37% and 7.20% residuals against that signed operator at nside 32 after
80 iterations. The more targeted limited-advection correction leaves diffusion positive,
solves with frozen nonnegative outgoing rates for each water column, and requires repeated
solves to converge. The undamped steady test uses ten outer solves at nside 64 for relative
update below 1e-7, takes 0.688 s for one season, and has 4.45e-8 nonlinear residual with
7.86e-16 ledger residual. The passive test and steady timing together isolate the cause and cost.

A posteriori local fallback uses a signed reconstructed advection trial and demotes neighboring
faces to donor-cell when water is negative. It restores nonnegativity after two or four SciPy
solves on the nside 64 cap cases, reverting 0.61% or 16.83% of faces. The native integrated
fixture requires four solves per season and reverts 8.1–8.5% of faces. This restores positivity in
the tested cases. Its runtime exceeds the gate by a wide margin.

### Latest compatible runtime comparison

The integrated harness uses four seasonal G1 winds and a synthetic 360×720 ocean grid, computes
the actual legacy current and temperature-advection kernels, remaps wind and SST, constructs
face and dual rates, solves and remaps precipitation. Geometry, wind projection weights and rain overlap
weights are cached. The latest remap uses 16×16 equal-area subpoints per output cell, reducing the
weighted constant-field RMS error to 0.59% with a 4.59% maximum. The source-normalized remap
closes its global ledger to roundoff. The dual run's static setup took 7.52 s.

| Path | Median (s) | Max sample (s) | Worst seasonal ledger |
|---|---:|---:|---:|
| Dual with donor-cell, full S1 | 1.186 | 1.210 | 3.49e-14 |
| Dual with donor-cell, S2a | 0.243 | 0.248 | 1.39e-14 |
| Dual with donor-cell, S2b | 0.737 | 0.745 | 4.92e-15 |
| Limited advection, S2a, undamped | 1.209 | 1.219 | 2.15e-14 |
| Linear reconstruction with local fallback, S2a | 1.728 | 1.753 | 6.52e-15 |

The donor-cell rows use five batches after one warmup, and the limited and local rows use
three after one warmup. Before the last donor-cell run the 16 GB host had 8.3 GB available,
pressure 1 and no recognized heavy runs. The ridge wake formula is an isolated transverse-mode
prediction, derived from the parabolic dispersion in the
[LFPM paper](https://gmd.copernicus.org/articles/15/2063/2022/). The open ridge spans a range
of transverse modes and additional along-wind depletion, so a centerline least-squares fit
cannot substitute for the isolated analytic check.

Reproduce from the issue worktree with `./bin/setup.sh --backend-only` and these commands
in order, with the established compute-budget check before each probe:

```sh
backend/.venv/bin/python bin/debug/rfc0022_dual_transport.py --out analysis/issue1088/dual-transport.json
backend/.venv/bin/python bin/debug/rfc0022_ridge.py --dual --out analysis/issue1088/dual-ridge.json
backend/.venv/bin/python bin/debug/rfc0022_wake_mode.py --out analysis/issue1088/wake-mode.json
backend/.venv/bin/python bin/debug/rfc0022_flux_correction.py --out analysis/issue1088/flux-correction.json
backend/.venv/bin/python bin/debug/rfc0022_limited_steady.py --relaxation 1 --out analysis/issue1088/limited-steady-undamped.json
backend/.venv/bin/python bin/debug/rfc0022_local_fallback.py --out analysis/issue1088/local-fallback.json
backend/.venv/bin/python bin/debug/rfc0022_runtime.py --dual --out analysis/issue1088/dual-runtime-final.json
backend/.venv/bin/python bin/debug/rfc0022_runtime.py --limited --relaxation 1 --samples 3 --out analysis/issue1088/limited-runtime-undamped.json
backend/.venv/bin/python bin/debug/rfc0022_runtime.py --local --samples 3 --out analysis/issue1088/local-runtime.json
PYTHONPATH=backend backend/.venv/bin/python -m pytest -q -n 0 backend/unit_tests/test_lfpm.py backend/unit_tests/test_lfpm_reference.py backend/unit_tests/test_healpix_faces.py
```

## Selected fast MVP

The owner selected two solstice moisture solves on the coarse HEALPix grid (`nside=64`
at density 4), with the positive diffusion dual, first-order upwind advection and
conservative `1/beta` parent-to-child precipitation prolongation. Use the regular
Rust solve with the nested coarse warm start disabled for the MVP benchmark. Keep the
evaporation active set, nonnegative vapor and cloud water, ocean current and SST
advection, and the conservative compatibility remap.

A follow-up synthetic comparison at `4dd2ef2b` used the same density-4 runtime harness
and remap, one warmup and five timed batches per configuration. It changed only the
season selection and nested warm start. Four coarse seasons without the warm start
took 229 ms median. The two coarse solstices without it took 150 ms, with global mean
rain +0.57% and land rain share +0.060 percentage points versus four coarse seasons.
The largest seasonal ledger residual for the two-solstice run was `1.44e-14`. These are
screening results from one synthetic fixture. The reproducible gate run and spatial rainfall comparison are below.

Follow-up upgrades:

- Reduce artificial crosswind mixing while retaining nonnegative water and the full
  climate runtime budget. The isolated diagnostic measured 618 km versus a 1,219 km
  analytic healing length at `nside=64`. The limited reconstruction reached 1,101 km
  in the passive test, and its coupled implementation required repeated solves.
- Revisit four seasons and native `nside=128` moisture transport after profiling shows
  enough headroom. Compare regional rainfall and seasonal contrasts before promoting either.
- Reuse static geometry and tangent bases, and cache terrain-dependent inputs with
  terrain-change invalidation. Evaluate a warm start or a stronger preconditioner only
  when a timing comparison shows a gain with the same water and rainfall checks.

### G2 result for the selected MVP

**Pass under the owner-selected criteria in [RFC revision #1092](https://github.com/adubey/mantle-bloom/pull/1092).**
This synthetic diagnosis gate uses the pinned [G1 wind diagnostic](https://github.com/adubey/mantle-bloom/pull/1086)
on the globe fixture and prescribed analytic circulations on the ridge and cold-land fixtures.
It exercises the water-accounting and conservation invariants in design principles 6 and 9.
No world seed or save entered the run. The fresh G3 worlds remain reserved.

```bash
./bin/setup.sh --backend-only
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 backend/.venv/bin/python \
  bin/debug/rfc0022_mvp.py --samples 7 --out-dir analysis/issue1088
```

Both densities run declinations `-0.409` and `+0.409` rad with positive dual diffusion,
first-order advection, saturation-limited evaporation and Rust S1 with the nested warm start
disabled. Density 1 runs wind and moisture directly at `nside=32`. Density 4 runs wind at
`nside=128`, averages child winds in Cartesian coordinates, solves moisture at `nside=64`
and transfers rainfall to `nside=128` with normalized `1/beta` child weights. The control
adds two equinoxes on the same grids. The run uses elevation-dependent condensation in the
globe fixture. The cold-land fixture additionally measures a temperature-sensitive variant.
The [numeric output](mvp.json) contains settings, per-season ledgers, iteration counts,
transfer residuals, map error norms, and individual stage timings.

| Annual synthetic globe | Density 1 | Density 4 | Change |
|---|---:|---:|---:|
| Global mean rainfall (mm/year) | 2,309.03 | 2,317.30 | +0.358% (limit 5%) |
| Land share of rainfall | 1.335% | 1.209% | −0.125 pp (limit 3 pp) |

Both zonal and finite-width ridges passed at both densities. Each ratio compares the same
latitude and longitude band against a flat control with the same coast, wind and evaporation.

| Density | Ridge | Windward / flat | Upstream plateau / flat | Downstream plateau / flat | Lee slope / flat |
|---|---|---:|---:|---:|---:|
| 1 | Zonal | 1.183 | 0.465 | 0.137 | 0.019 |
| 1 | Finite | 1.251 | 0.851 | 0.540 | 0.294 |
| 4 | Zonal | 1.179 | 0.373 | 0.064 | 0.007 |
| 4 | Finite | 1.231 | 0.636 | 0.316 | 0.191 |

Adding temperature sensitivity reduced annual rainfall over the synthetic polar land from
75.96 to 64.88 mm/year at density 1 and from 71.24 to 60.94 mm/year at density 4.
This is a sensitivity measurement, with the elevation-only variant used for the globe run.

All 36 budgeted solves (MVP, four-season controls, ridge, flat controls and cold land)
converged in S1. The largest reported evaporation minus effective rainfall ledger residual was
`1.44e-14` against `1e-12`. Independently summing the reported water fields gave
`3.51e-15` at worst. The minimum vapor and cloud columns were `1.68e-20` and
`1.67e-21 kg/m²`, respectively. Across annual and seasonal transfers, the largest
parent closure error normalized by peak parent rainfall was `1.84e-16`. Global
prolongation and the interface remap closed to `1.88e-16` or better. The compatibility
remap normalizes source coverage to roundoff. Its sampled overlaps put the area-weighted RMS
error of a uniform rainfall field at 0.57–0.59% locally.

### Seasonal map comparison

The same north–south shift appears in both runs. At density 4, the area-weighted
RMSE against the control was 189.09 mm/year for the annual map, 4.95 and 4.98 mm/year
equivalent for the two matched solstices, and 2.51 mm/year equivalent for their contrast.
The annual mean rose 0.57% when the equinoxes were omitted. Density 1 had RMSEs of
180.05, 12.77, 12.74, and 6.72 mm/year equivalent, respectively. The absolute rainfall
rates reflect the synthetic forcing and the simplified ocean/land pattern.

![Density 1 rainfall, solstices and four-season control](mvp-rainfall-density-1.png)

![Density 4 rainfall, solstices and four-season control](mvp-rainfall-density-4.png)

### Full density-4 timing

After one density-4 warmup, seven calls took **153.07, 148.93, 149.79, 149.51, 150.09,
149.65, and 154.25 ms**. Median **149.79 ms**, maximum **154.25 ms**, both below
**297.65 ms**. This was on 10-core arm64 macOS with one-minute load around 2.7.
The benchmark includes terrain gradients, wind input preparation, the native wind,
compatibility wind transfer, ocean currents and SST advection, moisture inputs,
face rates, both native LFPM solves, conservative prolongation and rainfall remapping.

| Stage | Median (ms) |
|---|---:|
| Terrain and wind inputs | 13.17 |
| Two native wind solves and pressure gradients | 13.13 |
| Wind remap | 5.50 |
| Ocean currents and SST advection | 49.05 |
| Moisture inputs and child weights | 11.17 |
| Face rates | 5.08 |
| Two native moisture solves | 51.43 |
| Annual blend, prolongation and rainfall remap | 1.26 |

Static geometry and overlap construction took 2.33 s at density 4 and are reported
separately from the steady diagnostic call. Map rendering and per-solstice transfer
audits use the same remapping code outside the timer. Exact wake healing, finer moisture
transport and four-season sampling remain follow-up work.

Validation used Ruff, the repository quality checks, and 22 focused LFPM, SciPy reference
and shared-face tests. The affected suite was skipped by request.
