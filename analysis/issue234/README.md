# Issue #234: Conservative HEALPix Ocean Solver Validation

Offline validation artifacts for draft PR #1324 (`backend/rust/src/ocean.rs`,
`backend/app/hydroclimate/ocean.py`).

## Reproduction

```bash
PYTHONPATH=backend backend/.venv/bin/python bin/debug/validate_ocean_earth.py \
  --save "$HOME/Documents/Mantle-Bloom Saves/earth-etopo2022.bloom" \
  --woa23 "$HOME/mantle-bloom-captures/issue234/data/woa23_decav_t00mn01.csv.gz" \
  --oscar "$HOME/mantle-bloom-captures/issue234/data/oscar_20130716.csv" \
  --nside 32 --days 180 --gravity 0.04 --upper-depth 300 \
  --ekman-coeff 0.015 --upwelling-coeff 0.10 --relax-days 120 \
  --out analysis/issue234/earth_etopo2022_nside32.json
```

## Datasets (stored outside Git in `~/mantle-bloom-captures/issue234/data/`)

- **NOAA ETOPO 2022** bathymetry & coastlines via `earth-etopo2022.bloom`.
- **NOAA World Ocean Atlas 2023 (WOA23)** 1° annual mean temperature
  (`woa23_decav_t00mn01.csv.gz`, SHA-256: `1961d384221d38c1a556c4d1ed63e454095adf58b7167769441b33b449696d3c`).
- **NOAA/ESR OSCAR (`jplOscar`)** single 5-day composite (`2013-04-27`, 2° stride,
  12,853 rows; SHA-256: `b720eb392757a17c82f420bec1043a817846513e0dde3deff93938fbd2e12f9f`).
  Note: this is a snapshot reference check, not a full multi-year annual climatology.

## Interpreting SST metrics

`ocean.zonal_equilibrium_sst()` is a 3-parameter latitude-only fit to WOA23, so raw SST
RMSE (`~2.2-2.4 °C`) mostly reflects that 1D baseline rather than 2D ocean transport.
Use `sst_zonal_anomaly_rmse_c` and `sst_zonal_anomaly_corr` (introduced after peer review)
to evaluate how well 2D ocean circulation reproduces regional zonal SST structure such as
western boundary warming and eastern boundary cooling.
