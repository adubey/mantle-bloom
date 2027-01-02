# ![](docs/img/mantle-bloom-readme.png) Mantle-Bloom



![Mantle Bloom animation](MantleBloom.webp)


Mantle-Bloom is a geophysics engine for educators, students, world builders and Earth Science enthusiasts.

**Try it online:** [mantle-bloom.com](https://mantle-bloom.com) — no install needed.
Download and run it yourself, or build the standalone desktop binary (below).

Support the project: [Buy Me a Coffee](https://buymeacoffee.com/mantlebloom).

## What it simulates

- **Tectonics:** a sphere tiled into moving plates (sparse adaptive quad
  surfaces) with coupled plate motion, collision/subduction, rifting,
  merge/split, faults, volcanism, mantle plumes and cratons.
- **Climate:** temperature, humidity, precipitation, biomes and an always-on
  atmospheric wind solver, plus diagnostic ocean currents.
- **Surface:** erosion, rivers and lakes (an explicit lake hierarchy),
  glaciers and ice sheets, sea level and coastlines — all stepped together
  with the plates.

## Lessons

Short, guided lessons for students, one step at a time, each running on the
real model. They live at [mantle-bloom.com/lessons](https://mantle-bloom.com/lessons).

- **[How does sea level move the shoreline?](https://mantle-bloom.com/lessons/sea-level)**
  — Guess how much land a 100 m rise in sea level would flood, then raise and
  lower the sea on a real map of Earth and compare your guess with what the
  model does.
- **[What does a river do when its outlet drops?](https://mantle-bloom.com/lessons/river)**
  — Lower the height a river drains to and watch the cut travel upstream,
  over thousands of years.
- **[Which side of a mountain range is wetter?](https://mantle-bloom.com/lessons/rain-shadow)**
  — Watch rain fall on a mountain range, then turn the wind round and see
  the dry side move.
- **[How does a glacier answer a changing climate?](https://mantle-bloom.com/lessons/glacier)**
  — Warm or cool a mountain valley and watch the snowline move at once
  while the glacier's end lags behind.
- **[Where is the water, and how long does it stay?](https://mantle-bloom.com/lessons/water)**
  — Work out how long water stays in the ocean, the air, rivers, lakes and
  ice, then see what a sunnier planet changes.
- **[Where does water go in a watershed?](https://mantle-bloom.com/lessons/watershed)**
  — Trace rain and snow downhill to a river outlet, sort the annual water
  budget from stored water, and see what happens when rainfall doubles.

## Where to look

- **[docs/architecture.md](docs/architecture.md)** — stack, request flow, how
  world state is held, access control, the public viewer, running and
  checkpointing, and the replay log.
- **[docs/simulation-model.md](docs/simulation-model.md)** — the actual model:
  plate-local frames, mantle flow, boundary evolution, merge/split,
  projections, climate, hydrology and glaciation, and why each
  simplification was an acceptable line to draw. Topic pages live under
  `docs/simulation-model/`.
- **[docs/model-comparisons.md](docs/model-comparisons.md)** — how well Earth climate and
  plate motion match maps and published reconstructions.
- **[docs/related-work.md](docs/related-work.md)** — how Mantle-Bloom compares
  with CESM, GPlates and ASPECT, their licences, and the Earth data it uses.
- **[docs/design-principles.md](docs/design-principles.md)** — the principles
  a model change is judged against.
- **[docs/api-reference.md](docs/api-reference.md)** — the full HTTP surface:
  the world registry and per-world routes (`generate`, `step`, `run`,
  `render`, inspectors, save/import/load, animation), the public viewer
  routes, login and billing routes, and `GET /healthz`.
- **[docs/hosting.md](docs/hosting.md)** — the current Railway deployment at
  [mantle-bloom.com](https://mantle-bloom.com): the single-replica,
  multi-world registry (capped at 2 worlds on Railway), the checkpoint
  volume, the idle simulation worker, OAuth/Polar configuration, and the
  security notes. [docs/local-hosting.md](docs/local-hosting.md) covers
  running and signing in on your own machine.
- **[docs/debugging.md](docs/debugging.md)** — index of the debugging tools:
  offline `python -m app.*` dumps, replay logs, the `?deb`-gated debug views
  and panels, and the `bin/debug` scripts.
- **[docs/packaging.md](docs/packaging.md)** — building the single-process
  desktop binary (`bin/package.sh`).
- **[docs/save-compatibility.md](docs/save-compatibility.md)** — the `.bloom`
  save format (currently v5) and which older saves this build still reads.

## Getting started

### Prerequisites

- **Python 3.10+** for local runs (backend: FastAPI, uvicorn, numpy, scipy,
  pytest, ruff — `backend/requirements.txt`, with exact versions pinned in
  `backend/constraints.txt`). CI, the Docker image and the hosted service
  run CPython 3.14, so prefer that for identical simulation results.
- **A stable Rust toolchain** (`cargo`, via [rustup](https://rustup.rs)) to
  build the required `mantle_bloom_rust` PyO3 extension. `./bin/setup.sh` builds it
  for you. If the backend reports an incompatible extension, run
  `backend/.venv/bin/python bin/build_rust.py --locked` and restart the backend.
- **Node.js 20+** (frontend: React + TypeScript + Vite — `npm ci` in
  `frontend/` pulls in everything, including TypeScript itself).

### First-time setup

```bash
git clone https://github.com/adubey/mantle-bloom/
cd mantle-bloom
./bin/setup.sh
```

Creates `backend/.venv`, installs the pinned backend deps into it, builds
the Rust extension, and installs the frontend deps from `package-lock.json`.
Safe to re-run after pulling; run it in each new git worktree too.
`PYTHON=/path/to/python3.x ./bin/setup.sh` picks the interpreter. To upgrade
the pinned versions on purpose, run `./bin/pin_deps.sh` and commit the diff.

### Running it

```bash
./bin/restart.sh
```

Builds the frontend and starts the **single-process app** in the background
on `:8000` — FastAPI serves the frontend bundle from its own origin
(`backend/app/desktop.py`), the same setup `bin/package.sh` freezes into a
binary. Waits for it to respond, then prints the URL. Open
`http://localhost:8000`, create a world, then **Generate**, then **Step** or
**Play**. Local runs need no login.

For active frontend work, `--dev` runs the **two-process** setup instead —
uvicorn plus the Vite dev server (hot module reload) on `:5173`:

```bash
./bin/restart.sh --dev   # then open http://localhost:5173
```

`--port` / `--frontend-port` (the latter `--dev` only) move the ports;
`--stay-awake` wraps the processes in `caffeinate`. Logs land in
`/tmp/mantle-bloom-<port>.log` (and
`/tmp/mantle-bloom-frontend-<frontend-port>.log` in `--dev`).

Stop everything with `./bin/stop.sh` (pass the same `--port` you started
with, if any).

### Choosing a thread count

`bin/restart.sh`, the standalone desktop app and the hosted service default to
`auto`. Programmatic use, including importing `app.main` directly, and offline
commands under `bin/debug` default to **one** compute worker so parallel jobs can
share a machine. Use a positive number to limit compute
workers for **every world in the backend process**, including generation, Step, Play,
animations and server-side rendering. Use 1 for serial computation. Restart to change it.

```bash
./bin/restart.sh --threads 4
./bin/restart.sh --dev --threads 1
export MANTLE_BLOOM_THREADS=4
./bin/restart.sh --threads auto    # override the environment for this launch
```

The desktop executable, `python -m app.desktop` and `bin/debug/profile_phases.py` also
accept `--threads N` or `--threads auto`. For Uvicorn or hosted deployments set
`MANTLE_BLOOM_THREADS` on the service. The flag wins over the environment. Valid values
are `auto` and integers from 1 through 1024. Choose a count your machine can support.

In Python, import `app.compute_threads` before NumPy or SciPy. The world, save,
render and server entry points do this for you. A library that has already
initialized its own thread pool may ignore later environment changes.

For offline scripts, including those that import NumPy first, use
`bin/with_threads.py` to set the limit before the command starts. Omit its flag
to use the environment setting or the one-worker default. For example, run a
profiler or check the settings in a fresh process with the same environment.

```bash
PYTHONPATH=backend ./bin/with_threads.py --threads 2 backend/.venv/bin/python bin/debug/profile_phases.py --scenarios step --steps 1
PYTHONPATH=backend ./bin/with_threads.py --threads 2 backend/.venv/bin/python -m app.compute_threads
```

The check prints the initialized Rayon and render pool sizes, the seasonal worker
limit and the large SciPy query setting. The count is a ceiling. H.264 encoding
always uses one worker so changing the count keeps decoded frames reproducible
on the same build. This can slow video export.

Each process gets its own budget. Batch job counts and pytest's `-n` are separate.
Request handling, I/O, browser rendering and other support threads can still appear in
a process monitor. See [how scheduling works](docs/architecture.md#compute-threads).

### As a standalone desktop binary

`./bin/package.sh` bundles the single-process app into a self-contained
executable (no Python or Node needed to run it, opens a browser on launch)
under `dist/`. Run it on the OS you want to ship for — PyInstaller doesn't
cross-compile; CI (`.github/workflows/package.yml`) produces the macOS and
Windows builds. See [docs/packaging.md](docs/packaging.md).

### Running the tests

```bash
./bin/unit_test.sh
```

Runs the backend's fast unit tests (`backend/unit_tests/`, every test well
under a second). Extra arguments are forwarded to pytest, e.g.
`./bin/unit_test.sh -k biome`.

The frontend has its own suite in `frontend/tests/` (Node's built-in
test runner via `npm test`):

```bash
cd frontend && npm test
```

When you're iterating on a handful of files, run only the tests actually
affected by your changes (committed since `main` plus anything uncommitted)
instead of the whole suite:

```bash
./bin/affected_test.sh
```

It maps changed files to test files through `app`'s own import graph — a
module's own tests, plus every module that transitively imports it — and
falls back to the full suite whenever that mapping can't be trusted. It's
the pre-push check, the same one CI runs on every PR; CI runs the full
suite on a schedule.

The suite's slow, full-simulation tests (many-step integration/determinism
checks, anywhere from a few seconds to several minutes each) live
separately in `backend/stress_tests/`, run with:

```bash
./bin/stress_test.sh
```

Lint and quality gates: `backend/.venv/bin/ruff check` for Python,
`cd frontend && npm run lint && npm run build` for the frontend, and
`./bin/quality_check.sh` for dead/duplicate code.

## Project layout

```
mantle-bloom/
  backend/
    app/             # simulation pipeline + FastAPI routes — see docs/architecture.md
      hydroclimate/  # climate, hydrology, lakes, glaciers, erosion
    rust/            # mantle_bloom_rust PyO3 extension (spatial index, tectonic/hydro kernels)
    unit_tests/      # fast pytest suite (well under a second per test)
    stress_tests/    # slow pytest suite (full-simulation integration/determinism checks)
  frontend/
    src/             # React + TypeScript + Canvas map viewer
    tests/           # node --test suite (cd frontend && npm test)
  docs/              # architecture, simulation model, API, hosting, debugging
  rfc/               # model-change proposals and their lifecycle
  .railway/          # Railway deployment as code (railway.ts) — see docs/hosting.md
  Dockerfile         # hosted image: frontend build + Rust extension + Python runtime
  bin/
    setup.sh         # create backend/.venv, build Rust ext, install backend + frontend deps
    pin_deps.sh      # regenerate backend/constraints.txt (deliberate dependency upgrades)
    restart.sh       # start/restart the single-process app (--dev for the Vite HMR setup)
    stop.sh          # stop everything restart.sh started
    package.sh       # build the self-contained desktop binary (see docs/packaging.md)
    unit_test.sh     # run the backend's fast unit test suite
    affected_test.sh # run only the unit tests affected by this branch's changes
    stress_test.sh   # run the backend's slow, full-simulation test suite
```

## License

GPL-3.0 — see [LICENSE](LICENSE).
