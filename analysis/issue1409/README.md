# Application-wide compute workers

## Results

Automatic, one and four workers each reproduced all six simulation checkpoints. The five source images were pixel-identical in all three modes. The five decoded video frames also matched after fixing H.264 encoding at one worker. The first experiment varied encoder parallelism and failed this check.

| Metric | Control | Experiment (#1409, see run notes) | Δ | Variability | Target | Status |
| --- | ---: | ---: | ---: | --- | --- | --- |
| Checkpoint differences vs main `6c98aa1c` | 0 | 0 of 18 | 0 | None allowed | 0 | PASS |
| One-worker recheck vs main | 0 | 0 of 6 | 0 | None allowed | 0 | PASS |
| Launcher recheck vs main, 1 and 4 workers | 0 | 0 of 12 | 0 | None allowed | 0 | PASS |
| Different source RGB sequences vs candidate auto | 0 | 0 of 2 | 0 | None allowed | 0 | PASS |
| Different decoded RGB sequences vs auto, variable encoder | 0 | 2 of 2 | +2 | None allowed | 0 | FAIL |
| Different decoded RGB sequences vs auto, serial encoder | 0 | 0 of 2 | 0 | None allowed | 0 | PASS |

### Replay details

Each cell gives elapsed seconds for the full run and average cores (process CPU seconds divided by elapsed seconds). Each column is a single run per input on a 10-core Apple Silicon host with 16 GB RAM. Load varied. These are correctness checks and cannot establish a speedup.

| World | Main | Auto | 1 | 4 | 1 recheck |
| --- | ---: | ---: | ---: | ---: | ---: |
| Generated, 4 steps | 36.24 / 1.34 | 38.38 / 1.32 | 47.43 / 0.97 | 38.25 / 1.20 | 44.49 / 1.00 |
| Earth, 2 steps | 34.73 / 1.22 | 37.42 / 1.20 | 36.36 / 1.00 | 31.71 / 1.15 | 35.29 / 1.00 |

[Checkpoint fingerprints, CPU time and peak memory](checkpoints.json) record one copy of each identical fingerprint. The main references also match the #1403 reference fingerprints. We took the measurements while developing `1145aada`. After tightening the scheduling locks and restoring direct exception propagation in the single-season path, we repeated both one-worker runs (`1-final`). Fresh-process tests separately verified native pool sizes, query workers, season limits, encoder configuration and environment precedence.

The original runs set `MANTLE_BLOOM_THREADS` directly. The profiler imports NumPy
through `animation_exact` and `app.persistence` before loading the compute policy,
so those runs alone cannot establish that BLAS was limited. We repeated both explicit
modes with the offline launcher on the simulation path from `096ed4a5`. This put the
library settings in place before Python started. All 12 checkpoints matched the same
main references. The generated one-worker run overlapped other tests. The timing
and peak memory for each run are under `launcher-1` and `launcher-4` in the JSON.

Use the profiler from `d4889bea`, the saves and checksums in the linked investigation below and a release build in each tree. Resolve `made-up-seed2095303944-d4-settled.bloom` for `generated` or `earth-etopo2022-settled.bloom` for `earth` via `bin/b2_saves.py resolve`. Set `BASE`, `TREE`, `PROFILER`, `CAP`, `WORLD` and `SAVE` to the baseline, candidate, profiler and capture directories, world label and resolved save. Run one process at a time with a budget check before each launch. Omit the profiler's own thread override.

```bash
export PYTHONHASHSEED=0
unset MANTLE_BLOOM_THREADS
PYTHONPATH="$BASE/backend" "$BASE/backend/.venv/bin/python" \
  "$PROFILER/bin/debug/profile_step_scaling.py" "$WORLD" "$SAVE" --out "$CAP/$WORLD-base.json"
# Repeat with MODE set to auto, 1 and 4.
PYTHONPATH="$TREE/backend" "$TREE/bin/with_threads.py" --threads "$MODE" "$TREE/backend/.venv/bin/python" \
  "$PROFILER/bin/debug/profile_step_scaling.py" "$WORLD" "$SAVE" \
  --reference "$CAP/$WORLD-base.json" --out "$CAP/$WORLD-$MODE.json"
```

### Render and video checks

The generated save has SHA-256 `53869a4234a09268a3b663dd8de05e624671b6b1f818da82475376636fdd39ae`.
Run [the render check](../../bin/debug/check_thread_render.py) once per mode with that save.
Check the compute budget before each run. Use the same codec build throughout.

```bash
# Repeat with MODE set to auto, 1 and 4.
MANTLE_BLOOM_THREADS="$MODE" PYTHONPATH=backend backend/.venv/bin/python bin/debug/check_thread_render.py "$SAVE"
```

In a fresh process per mode, load the same generated save without stepping. Render five 640 × 360 Eckert IV elevation images with `render_image.render_png` using Z rotations of 0, 0.03, 0.06, 0.09 and 0.12 radians. Convert each PNG to RGB with Pillow and feed the same bytes to `Mp4FrameEncoder.add_rgb`. Flush, close and decode all five frames with PyAV as RGB24. Hash concatenated frames in order with SHA-256.

All three source sequences gave `270f3904b58b74f4c14f9b77bca94f6ca47c2f5cec183e7ece139315fa8a2bb0`. The initial experiment at `e758f04e` varied libx264 parallelism and gave different decoded hashes.

| Workers | SHA-256 after H.264 |
| --- | --- |
| auto | `3743410a79a4f78d4e2ea2186c26a5a758b16bd4735b5a25707a93baa0bde2a5` |
| 1 | `b4f48da746341b4ce551801cfa696b0d8a0ba42f6af5de5f0d3c3a36fe563f93` |
| 4 | `15f1bf2a59650e8f2f04e9cb65792da394cd66326f1bdaf785c3e00c158d84b9` |

The #1403 experiment kept codec settings fixed. The initial #1409 implementation let the requested count control libx264. Encoding the same synthetic input at different counts reproduced the difference independently of the simulation. The final check uses one encoder worker for all three runs. Every source hash still matched the one above and all three decoded hashes matched the initial one-worker result, `b4f48da746341b4ce551801cfa696b0d8a0ba42f6af5de5f0d3c3a36fe563f93`. This checks the decoded pixels on the same build. Serial encoding may reduce export throughput.

## Verification plan

Compare detached main `6c98aa1c` with the #1409 implementation based on `dd49a9c9`. The only change between those main revisions is an unrelated analysis report. Use the [#1403 profiler](https://github.com/adubey/mantle-bloom/tree/d4889bea/analysis/issue1403) with no diagnostic overrides. Run the same generated input (seed 2095303944, four steps) and settled Earth (seed 1, two steps) with the original checksums and controls. Hold the release build, Python hash seed zero, 10 kyr step, resolve settings, 50-year lake slices, 250-year ice slices and saved grid densities fixed. Check compute budget before every process.

We expect zero differences, with zero variability allowed, at every step between automatic main and the new automatic, one-worker and four-worker settings. Compare full exact-save manifest excluding the prepass timer and all named array payloads. Reject any mismatch. Confirm native pool sizes in fresh subprocesses and compare render outputs. Runtime is descriptive only. The goal is control over parallelism without a model change, so no speedup is required. Other users of the machine can affect elapsed time.
