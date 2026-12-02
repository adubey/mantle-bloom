# RFC 0022 Phase 5 verification

[Phase 5](../../rfc/0022-annual-climate-wind-and-lfpm.md#phase-5-unit-tests-diagnostics-and-documentation)
links the Rust and Python tests for wind, LFPM, coupled climate, and saved worlds.
The [Phase 4 save evidence](../issue1109/README.md) covers legacy CFD state and
cached humidity. The four source saves and raw Phase 4 outputs matched their
recorded SHA-256 hashes at handoff.

## Saved-world climate diagnostic

Run the snapshot on the checksum-verified seed 443034896 world at 6.2 Myr from
the [Phase 4 compatibility fixtures](../issue1109/save-compatibility.json).

```bash
backend/.venv/bin/python bin/debug/measure_climate_fields.py mantle-bloom-seed443034896-6200000y.mbworld --myr 0 --out climate.json
```

| Measure | Result |
| --- | ---: |
| Area-weighted mean land rainfall | 196.195 mm/year |
| Area-weighted mean ocean rainfall | 3002.168 mm/year |
| Area-weighted global mean rainfall | 2172.430 mm/year |
| Maximum seasonal atmospheric ledger residual | 9.83e-15 |
| Rainfall interface residual | 1.97e-16 |
| Maximum parent transfer residual | 9.22e-17 |
| Seasonal residence time | 1.195–1.196 days |
| Seasonal ocean evaporation share | 99.48–99.58% |
| Seasonal ocean effective precipitation share | 97.64–97.66% |

The regional report includes an equatorial-to-subtropical ocean rainfall ratio
of 3.865, an interior-to-near-coast land ratio of 0.086, and eight matched current
bands. This is one compatibility fixture. The acceptance cohorts reserved in
[#1097](https://github.com/adubey/mantle-bloom/issues/1097) and
[#1107](https://github.com/adubey/mantle-bloom/issues/1107) were held out.
