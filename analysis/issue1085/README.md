# RFC 0022: HEALPix G1 diagnostic

## Status and scope

The project owner requested a HEALPix rerun of G1 after the [lat–long/HEALPix grid comparison](https://github.com/adubey/mantle-bloom/issues/1083#issuecomment-7271994241). This is a standalone diagnostic and native kernel prototype, not production climate integration or a demonstrated HEALPix LFPM. The owner-reviewed RFC revision in [PR #1087](https://github.com/adubey/mantle-bloom/pull/1087) selects HEALPix nside 128 for G1 wind and gradients while retaining the equirectangular grid for the G2 LFPM. G1 results below are assessed against that revised gate. G1's wind deficiencies concern design principles 2 (useful runtime), 3 (aggregate fast processes), and 8 (process physics). The concrete checks below measure the requested readiness criteria.

## Inputs and reproduction

The diagnostic was [preregistered](https://github.com/adubey/mantle-bloom/issues/1085#issuecomment-7272074205). It uses no world seed, save, timestep, or G3 held-out data. On `origin/main` base `28fbb1facc85103777533959457ca36c8892e57d`, it builds HEALPix nside 32, 64 and 128 (12,288, 49,152, 196,608 equal-area cells) using the repository's existing grid and least-squares gradient. The 128 grid has about 0.46° equal-area linear scale; the RFC's 360×720 lat–long reference has 259,200 cells and is not identical sampling.

```bash
./bin/setup.sh
backend/.venv/bin/python bin/debug/rfc0022_healpix_g1.py --out analysis/issue1085/healpix-g1-gamma100.json
backend/.venv/bin/python bin/debug/rfc0022_healpix_native.py --out analysis/issue1085/healpix-native-gamma100.json
backend/.venv/bin/python bin/debug/rfc0022_healpix_era5.py --reference <era5_seasonal_wind_reference.json> --out analysis/issue1085/healpix-era5-gamma100.json
backend/.venv/bin/python bin/debug/rfc0022_healpix_monsoon.py --out analysis/issue1085/monsoon-sensitivity.json
backend/.venv/bin/python -m pytest -n 0 backend/unit_tests/test_healpix_wind_probe.py
```

The scorecard input is #1078's [ERA5 reference](https://github.com/adubey/mantle-bloom/blob/1172e8e8594bdfab198f968986e7f5590c9380b4/analysis/issue1078/era5_seasonal_wind_reference.json), SHA-256 `6133559d93f868dd0e17c499fddf82f03d9c29493bab3f661bcce8309eeb76c8`. It is checked by the script. The synthetic globe uses a smooth continent, a pressure belt built from `sin(latitude)`, and four declinations −0.409, 0, +0.409, 0 radians. Synthetic land seasonal anomaly is `200 sin(declination) sin(latitude) × (continent − zonal_mean(continent))`; its maximum absolute value is 19.8 K. Two smaller contrasts (60 and 150 K coefficient) did not reverse the sampled coastal mean. The current larger contrast was chosen for the synthetic monsoon test, not fitted to observations. The thermal-low coefficient is 100 Pa/K; a preregistered sensitivity comparison against 70 Pa/K is in [monsoon-sensitivity.json](monsoon-sensitivity.json). At 70 Pa/K the sampled box reverses from −2.04 to +0.24 m/s and 13.2% of its cells reverse individually; at 100 Pa/K it reverses from −2.70 to +0.96 m/s and 24.3% of cells reverse. Both stay within the ocean band and lowland mean bounds. This is a modest, patchy reversal rather than a validated Earth monsoon. The eddy profile includes a 4 m/s polar Gaussian, which is a sensitivity parameter, not an independently validated Earth climatology.

## Synthetic readiness results

On the nside-128 synthetic globe ([full output](healpix-g1-gamma100.json)):

| G1 check | Result |
|---|---|
| Ocean effective speed | All 72 hemisphere × 10° band × season means lie in 4–12 m/s; season ranges are 4.08–11.91 m/s. |
| Trades and westerlies | Ocean band-mean eastward wind is −3.51 to −5.95 m/s in 0–25° and +3.64 to +3.87 m/s in 35–60°, across hemispheres and seasons. |
| Equatorial convergence | Equinox mean northward wind within 0–3° is −2.47 m/s north and +2.47 m/s south; all sampled fields are finite. |
| Land slowdown | 35–55° lowland mean speed is 4.46–4.97 m/s. |
| Monsoon | The specified west-coast box (20–40°N, 40–60°W) has mean eastward wind −2.70 m/s in January and +0.96 m/s in July. This is a synthetic box-mean reversal, 24.3% of cells in that box reverse individually. |
| Ridge | With 8 m/s incident flow and a prescribed local obstacle height, the low 300 m case has mean `Fr=6.25` and unchanged 4.74 m/s upslope inflow; the high 3,000 m case has mean `Fr=0.627` and reduces that component to 2.83 m/s. This test prescribes obstacle height directly; production extraction of height above regional terrain still needs design and verification. |
| Drag residual | Maximum pre-blocking residual is below `7e-16` on these fields. A separate 100,000-point random force check over `[-0.005,0.005] Pa/m` and latitudes `sin(phi)∈[-1,1]` found residual `6.21e-16` using seven Newton iterations. Six iterations gave `1.42e-12` in that probe and were not retained. This is a bounded check, not a global proof of convergence. |

The analytic spherical-pressure gradient comparison yields polar normalized RMS error 0.01774, 0.00722 and 0.00274 at nside 32, 64 and 128 respectively (solstice), and all sampled winds are finite. The analytic profile is a smooth function of Cartesian coordinates; this avoids the earlier latitude-only pole cusp. This convergence demonstrates the tested field's behavior, not all possible terrains or forcings. `astropy_healpix` emitted `invalid value encountered in neighbours_nested`; the grid masks absent neighbors and outputs remained finite.

## Runtime and native parity

The NumPy-orchestrated full four-season reference takes 0.13–0.14 s at nside 128. The Rust probe implements pressure and seven-iteration drag/blocking around the existing native HEALPix gradient, with four seasons called concurrently. After two warmups, 20 samples had median **25.67 ms**, range **23.87–29.97 ms**, below the 40 ms reference in this run ([samples and parity](healpix-native-gamma100.json)). It includes the four pressure fields, native HEALPix gradients, momentum solve, synthetic ridge blocking and output allocation. Grid construction, static geographic basis, land mask, thermal basis, eddy profile, terrain gradients and relief are precomputed and excluded. This diagnostic did not separately time seasonal input construction. Per the revised RFC, report that preparation cost separately during G2 and include both preparation and HEALPix-to-LFPM transfer in the integrated runtime against the 0.29765 s budget; the 25.67 ms measurement is the wind solve only. A host budget check immediately before the run reported 16 GB installed, 9.1 GB available, pressure 1, load 5.3 across 10 cores, and no recognized heavy runs. The global Rayon pool is shared, and these timings do not guarantee a worst case under contention.

For all four seasons, native pressure differs from the independent NumPy reference by at most `1.46e-11 Pa`; native wind and blocking components differ by at most `1.37e-12 m/s`. The two native unit tests pass. The probe's pressure forcing and terrain inputs are synthetic, and the existing global Rayon pool is not an integrated production scheduling policy.

## Non-blocking ERA5 scorecard

The [scorecard](healpix-era5-gamma100.json) samples #1078's mask and reference fields onto the same nside-128 grid by nearest reference node, with equal-area means for the same ocean cells. The reference is six-hourly, 61-day-smoothed conditional climatology rather than full hourly data. For model forcing the Earth mask is smoothed on nside 32 with 100 neighbor-blend passes, then sampled back to nside 128; the thermal input is an idealized seasonal land/ocean proxy and the terrain is flat. This is not a calibrated Earth atmospheric reconstruction. The 80–90°S band has no ocean samples; near-zero observed band vectors make relative magnitudes unstable.

| Season | Available bands | Vector magnitudes within ±25% | Mean scalar speeds within ±25% |
|---|---:|---:|---:|
| January | 17 | 4 | 11 |
| April | 17 | 2 | 8 |
| July | 17 | 5 | 4 |
| October | 17 | 3 | 8 |

The old ±25% criterion is informational under the revised RFC, and these metrics do not validate sub-seasonal eddy physics or omitted wind–moisture covariance.

## Disposition and remaining work

The synthetic HEALPix wind prototype meets the revised G1 directional, speed, convergence, lowland, ridge, drag-residual and wind-solve timing checks at nside 128. The owner-approved monsoon relaxation makes the patchy coastal reversal informational rather than blocking. The revised RFC selects HEALPix for G1; the diagnostic scorecard and numerical limitations below remain part of the record. G1 passes on this standalone diagnostic. Seasonal input-construction cost is not part of the G1 40 ms wind-solve limit; G2 must measure it separately and count it, along with grid transfer, in the integrated 0.29765 s budget. The polar-eddy parameter, strong synthetic monsoon forcing, static terrain precomputation, and six/seven-iteration sensitivity are limitations, not calibrated physical conclusions. G2's conservative LFPM face-flux operator, water closure, positivity and integrated performance have not been implemented or tested, and cannot be inferred from the HEALPix least-squares gradient. RFC #1087 retains an equirectangular LFPM, so G2 must specify and test the spherical vector and face-flux transfer from HEALPix winds, including its cost. This G1 pass authorizes proceeding to the G2 diagnosis gate; it does not pass G2/G3 or authorize production implementation. Do not use exposed tuning worlds as held-out evidence.
