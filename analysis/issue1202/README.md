# /range frame allocation (#1202)

At 500 m, Play now reuses 48.25 MB of decoded pixel storage and the five terrain textures.
The baseline allocates another 48.25 MB and replaces five textures per frame. The fixed
frontend completed 50 backend steps in Firefox with the mouse moving over the map, no
page/console errors and no WebGL context loss.

**The reported intermittent OOM did not reproduce on this Mac, including on the baseline.**
These measurements confirm the allocation churn and its removal, not that churn was the
sole cause of the earlier failure. In particular, they do not reproduce the software-only
Firefox environment described in the issue's comment.

## Measurement

Run date: 2026-12-09. Baseline: detached `origin/main` at `6be576b9`. Fixed: the
implementation in this PR. Firefox 159.0, headless, reported WebGL renderer
`Apple M1, or similar`, viewport 1100 × 760. Seed 1, default controls, 2000 × 2000 cells
(500 m), 250 × 250 rainfall cells, 20,000 years per backend step. The real Play button
stepped the backend; these were not mocked responses. A minimal local FastAPI host mounted
the unchanged `range_api.router` and each arm's built frontend. The runs were sequential
and shared the same backend code. Other agents' simulation work overlapped these runs under
an explicit compute-budget override; elapsed times are not a performance comparison.

`bin/debug/range_browser_memory.mjs` instruments typed-array constructors and WebGL calls
before app startup. The array counter includes new Float32Array/Uint8Array backing stores
of at least 250,000 bytes; views into the fetched ArrayBuffer are excluded. It does not
measure Firefox's internal temporaries (including those from `TypedArray.from`), network
response buffers, JS heap size or GPU bytes. The decoder no longer uses the mapped
`Float32Array.from` path implicated by the earlier investigation.

The expected decoded storage is two 16 MB float grids, a 16 MB RGBA grid, and a 0.25 MB
rain grid: **48,250,000 bytes**. The wire response still needs about 28.125 MB per frame,
plus JSON metadata. Texture reuse removes allocation/deletion, not the uploads needed to
show changed terrain.

| Counter | Baseline | Fixed |
|---|---:|---:|
| New large decode storage per same-sized frame after first | 48,250,000 bytes | 0 bytes |
| New large decoded arrays per same-sized frame after first | 4 | 0 |
| Terrain texture creations/deletions per updated frame | 5 / 5 | 0 / 0 |
| Final cumulative large-array allocation | 2,557,250,000 bytes | 48,250,000 bytes |
| Final WebGL texture creations / deletions | 269 / 260 | 9 / 0 |
| Final texture storage calls | 272 | 12 |
| Final pixel-upload calls | 265 | 260 |
| Pointer moves during Play | 778 | 765 |
| Page/console errors / context losses | 0 / 0 | 0 / 0 |

The nine initial WebGL textures include three.js defaults; five belong to the range.
Counters cover startup, creation and settling as well as Play. The baseline picked up an
existing range before Create and decoded that extra frame; its initial sample also preceded
completion of Create. Therefore compare the steady per-frame increments above, not the
ratio of cumulative totals. Both arms reached 1.00 Myr (50 fresh steps) and settled at
1.02 Myr because a step was already in flight when Pause was clicked. Counter samples can
precede their scheduled draw; final counters include settling.

Raw compact counters and final UI statistics: [baseline.json](baseline.json),
[fixed.json](fixed.json).

## Repeating the check

Install Playwright and its Firefox browser separately, build the frontend, and start an
isolated app with the Rust extension built (for example `./bin/restart.sh --port 8203`).
Never point this diagnostic at the user's app: it creates a new range.

```sh
PLAYWRIGHT_MODULE=/path/to/playwright/index.mjs node bin/debug/range_browser_memory.mjs \
  --url http://127.0.0.1:8203 --steps 50 --out /path/to/result.json
```

The script checks Create completion before measuring; that synchronization was tightened
after the baseline run. It exits unsuccessfully on browser errors or failure to reach the
target, or on WebGL context loss. `--headed` runs the same interaction in a visible Firefox window.

## Verification and ownership

The session lends its last decoded buffers to the next response. The decoder validates the
payload and parses state before overwriting those buffers; it returns a fresh wrapper so
React publishes updated state. Pixel arrays represent the live view and must not be kept as
historical snapshots. Terrain and rainfall resolutions are checked independently. A texture
is disposed/replaced when dimensions or pixel type change, and the renderer disposes the
remaining textures on unmount.

Seven new tests cover buffer identity and changed values, independent resolution changes,
invalid frames leaving borrowed storage untouched, texture upload versions and replacement
disposal, and suture storage reuse. All 153 frontend tests pass. All 65,536 uint16 values
also produce the same float32 ice/rain results with the loop's scaling as with the old
mapped decoder.

Frontend lint and production build pass. Ruff and dead/duplicate-code checks pass.
`./bin/affected_test.sh --base origin/main` reports no affected backend tests. No simulation
model behavior changed; no replay A/B or full/stress suite was needed.
