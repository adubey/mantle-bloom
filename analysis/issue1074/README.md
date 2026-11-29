# RFC 0022 G1: seasonal wind validation

## Result

G1 **did not pass** at the RFC's listed baseline parameters. The closed-form PBL solver
passes the lowland roughness, equatorial regularity/convergence, seasonal east-coast
monsoon-reversal, and high/low ridge partition checks. Its four-season open-ocean speed
climatology is too weak outside the tropics: only 2 of 9 available absolute-latitude bands
are within the RFC's ±25% ERA5 criterion. G2 should wait until the pressure-belt mismatch
has an owner-approved resolution.

The mismatch is concentrated in the stationary subtropical-high and subpolar-low belts.
The model seasonal mean is 3.311 m/s in 20–30° and 1.888 m/s in 60–70°, versus ERA5
hemisphere means of 6.42–6.68 m/s and 7.34–8.62 m/s, respectively. It is also low in
30–40°, 50–60°, 70–80°, and 80–90°. The 0–10° and 10–20° bands pass.

## Reproduction

- Diagnostic commit: recorded in `g1_wind_validation.json`.
- Command: `backend/.venv/bin/python bin/debug/diagnose_geostrophic_ekman_wind.py --out analysis/issue1074/g1_wind_validation.json`
- Grid: 1° global grid, 181 × 360 cells; four static astronomical seasons at declinations
  −23.44°, 0°, +23.44°, and 0°.
- ERA5 input: checked-in `analysis/issue526/era5_wind_climatology.json`, WeatherBench2
  1990–2019 hourly climatology, 240 × 121 conservative regrid. SHA-256 is in the result
  JSON. No network data fetch was used.
- The comparison uses cosine-latitude area weights. Each modeled 10° absolute-latitude
  band is compared with both available ERA5 hemisphere means; the Antarctic 80–90° mean
  is absent from the reference artifact.
- This is a static diagnostic, so no simulation step size or runtime measurement applies.

## Baseline parameters

| Parameter | Value |
|---|---:|
| PBL depth | 1000 m |
| Thermal pressure coefficient, γP | 70 Pa/K |
| Thermal pressure smoothing, LP | 1000 km |
| ITCZ shift gain | 0.5 |
| Ocean / lowland / rugged land roughness | 0.0002 / 0.03 / 0.6 m |
| Brunt–Väisälä frequency | 0.01 s⁻¹ |
| Orographic wake factor | 0.15 |

These are the RFC §1.2–1.4 design values. The pressure-belt centers are 0°, ±30°, ±60°,
and ±89° with the documented pressure targets; belt widths are smooth Gaussian choices.

## Checks

| G1 check | Measurement | Result |
|---|---|---|
| Ocean 10 m speeds within ±25% of ERA5 | 2 / 9 absolute-latitude bands pass | Fail |
| Lowland annual mean 10 m speed | 4.435 m/s | Pass |
| Equatorial behavior | April flow converges from ±1°; all seasonal wind/pressure fields finite; maximum two-degree vector change 1.685 m/s | Pass |
| Synthetic east-coast monsoon | January eastward/offshore u = +1.196 m/s; July westward/onshore u = −3.986 m/s | Pass |
| Synthetic 3000 m ridge | incoming mean Fr = 0.856; mean blocked fraction = 0.210 | Pass |
| Synthetic 300 m ridge | incoming mean Fr = 8.562; mean blocked fraction = 0 | Pass |

The ridges are Gaussian cordilleras with a 2° longitudinal scale. Effective ridge height is
the positive elevation above the 500 km smoothed regional baseline. Ridge diagnostics are
sampled on the incoming flank between 20° and 40° latitude; this avoids averaging in flat
terrain that is not interacting with the barrier.

## Sensitivity and interpretation

A coarse global sensitivity multiplied every pressure-belt amplitude by 0.5–2.0 and every
belt width by 0.5–1.5. The best observed combination passed 5/9 bands, at 2× amplitudes and
0.5× widths; those amplitudes violate the RFC's stated pressure levels, so that combination
is not a viable calibration. This limited sweep is evidence of a mismatch, not proof that no
physically bounded zonal profile can fit.

The open-ocean speed miss means the proposed zonal pressure-belt plus steady PBL balance
does not yet demonstrate Principle 8's requirement that each process follow its own physics.
The RFC's falsification path calls for evaluating a two-layer linear baroclinic model if
ERA5-scale ocean winds cannot be reached without unstable regional overrides. This report
does not revise the RFC or its criteria; further exploration and the choice of model are
left for the owner.
