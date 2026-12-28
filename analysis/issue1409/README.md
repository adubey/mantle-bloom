# Application-wide compute workers

## Verification plan

Compare detached main `6c98aa1c` with the #1409 implementation based on `dd49a9c9`. The only change between those main revisions is an unrelated analysis report. Use the [#1403 profiler](https://github.com/adubey/mantle-bloom/tree/d4889bea/analysis/issue1403) with no diagnostic overrides. Run the same generated input (seed 2095303944, four steps) and settled Earth (seed 1, two steps) with the original checksums and controls. Hold the release build, Python hash seed zero, 10 kyr step, resolve settings, 50-year lake slices, 250-year ice slices and saved grid densities fixed. Check compute budget before every process.

We expect zero differences, with zero variability allowed, at every step between automatic main and the new automatic, one-worker and four-worker settings. Compare full exact-save manifest excluding the prepass timer and all named array payloads. Reject any mismatch. Confirm native pool sizes in fresh subprocesses and compare render outputs. Runtime is descriptive only. The goal is control over parallelism without a model change, so no speedup is required. Other users of the machine can affect elapsed time.
