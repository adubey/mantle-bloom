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
