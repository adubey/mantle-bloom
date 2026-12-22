# Issue #1297: lake-ledger transition

A live shoreline rise can export an opening lake store to the ocean without any lake
supply during that step. The lake solver books that export and the loss of liquid and ice
storage; the G3 diagnostic previously divided the residual by supply alone. On seed 11,
node/climate/fluid density 0.3, six plates, generated at Earth defaults and aged 1 Myr,
applying the `joint_extremes` live overrides and stepping 10 kyr gave an exported lake
volume of 1.2652933865919085e15 m³, zero lake supply, and a 0.185546875 m³ lake
residual (floating-point cancellation). The second step had zero residual. Total inventory
was 5.74671140375995e18 m³ and the first-step shoreline residual was 6.7e-9 relative;
the multiplier budget was exact. The land and river ledgers also recorded the export.

The gate now scales the lake residual by the largest of incoming supply, outgoing overflow,
and the sum of absolute liquid and ice storage changes, with a 1 m³ floor. This makes the
relative error reflect the volume participating in the ledger, including drawdown, while
the existing growth and absolute limits remain unchanged. The invariant is conservation
of physical water across reservoirs; a genuine one-percent deficit still fails the gate.
The correction changes the diagnostic, not the simulation or its inventory.

The full eval20 G3 step-size and multi-Myr water-multiplier rows must be rerun for complete
acceptance evidence; the single low-density reproduction does not replace those runs.

Reproduce the measured transfer and residual with:

```bash
PYTHONPATH=backend backend/.venv/bin/python -m pytest -n 0 -s \
    backend/stress_tests/test_water_inventory_transition.py
```

The denominator can increase on any lake drawdown, not only a live edit. At the existing
1e-6 limit, a 1e15 m³ transfer permits a 1e9 m³ residual; sums of absolute phase changes
can also exceed net throughput. Compare historical and current relative residuals only
after recomputing them with the same scale.
