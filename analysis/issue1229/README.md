# Lesson memory on Railway (#1229)

Measured 2026-12-11 on production (`mantle-bloom`, Pro plan), through the owner-only `GET /statusz`
added in #1231, with the ETOPO Earth lesson save already on the volume. Three `/statusz` readings
and one `railway metrics --memory --json` reading, taken by hand. One run, no repeats.

## Result

A worker serving only the lesson is about **424 MiB**, and the container about **522 MiB**
(see "After the intro shipped", one reading). With no worker running the container is about
**48 MiB**. The container peaked at **744 MiB of a 9.3 GiB limit (7.8%)**, with the lesson loaded
on top of the default world. Railway's Memory tab is the container cgroup's `memory.current`, so
budget against `used_bytes`.

All figures MiB, from `/statusz`.

| Reading | Container used | Container peak | Anonymous | Page cache | Public process | Worker |
|---|---:|---:|---:|---:|---:|---:|
| Idle, worker up (generation 1, uptime 550 s) | 478.5 | 483.8 | 350.1 | 119.7 | 67.6 | 363.3 |
| After one lesson request (uptime 595 s) | 728.8 | 729.2 | 570.0 | 149.0 | 67.7 | 584.7 |
| After the lesson session (generation 2, uptime 786 s) | 578.2 | 744.0 | 408.0 | 161.0 | 67.6 | 422.7 (peak 471.2) |

- **Lesson cost on top of a loaded world.** Between the first two rows the worker grows 221 MiB and
  the container's anonymous memory 220 MiB. The first row is a worker that had already restored
  the default world, so this is the lesson's cost added to that world, not its cost alone (a first
  version of this write-up called it the lesson's cost). The public process does not move, since
  the lesson lives in the worker.
- **No transient spike on the first request.** Worker peak equals its RSS (584.7 MiB) and the container
  peak is 0.4 MiB above the reading.
- **Sweep.** The container peak reached 744.0 MiB, 14.8 MiB above the single-request reading, which
  fits the render cache filling (about 0.75 MB per level, 41 levels, about 30 MB if complete). That
  peak is above Railway's window maximum below, so it came after 18:11:36 UTC. Whether the sweep
  completed is not known.
- **Memory is released when the worker retires.** The third reading is a new worker (generation 2,
  pid 80) and the container is 150 MiB below the lesson reading.
- **That new worker (422.7 MiB) is 59 MiB above the idle worker (363.3 MiB).** What it loaded
  was not recorded. It matches the lesson-only worker below (423.7 MiB), which suggests it was
  woken by the lesson without the default world; that was not confirmed.

## Railway's Memory tab

`railway metrics --service mantle-bloom --memory --json`, window 17:56:35 to 18:11:36 UTC:
`current_mb` 729.70, `max_mb` 781.80, `average_mb` 215.31, `limit_mb` 10239.999, `utilization_pct` 7.1.

Railway's "MB" is 976,562.5 bytes, not a megabyte or a MiB: the cgroup limit is 9,999,998,976 bytes
and Railway reports it as 10,239.999. In MiB (multiply by 0.9313) the maximum is 728.1, against
`/statusz` 728.8 at the lesson reading and a container peak of 729.2 at that time, within 0.15%.
Railway's figures therefore read about 7% high against MiB, and they include page cache.
The scale was fitted to the limit and assumed for the memory figures; the maximum agreeing with
`/statusz` supports it. `average_mb` is not meaningful: the window starts partway into the
container's life.

## After the intro shipped (#1235)

Taken on the fresh container after the deploy (generation counts workers started since boot).

| Reading | Container used | Anonymous | Page cache | Public process | Worker |
|---|---:|---:|---:|---:|---:|
| No worker yet (generation 0, uptime 84 s) | 48.5 | 43.1 | 1.5 | 64.4 | not running |
| Worker up after the lesson was opened (generation 1, uptime 431 s) | 522.0 (peak 523.3) | 410.5 | 102.4 | 66.8 | 423.7 (peak 423.7) |

- **Floor with no worker: about 48 MiB.** Railway's `current_mb` 51.54 is 48.0 MiB in MiB, against
  48.5 from `/statusz`, which is a second check on the 0.9313 scale. At Railway's $10 per GB-month
  for memory that is very roughly $0.50 a month, against about $6 a month if a worker stayed up
  all month; this was not checked against how Railway rounds its billing units.
- **A worker serving the lesson alone: about 424 MiB**, which matches the issue's local estimate
  of about 420 MB. This assumes the worker was woken only by the lesson (the reading was taken
  after the lesson was opened, without the admin page). If so, the lesson-plus-default-world
  figure (585 MiB) is this plus about 160 MiB for the default world. Not confirmed: opening the
  site's default world and reading `/statusz` again would show it.
- **Browser fetch time for the first map, one round, worker asleep: 5 s** (the `curl` rounds above
  were 3.85 to 4.20 s). The first request on a fresh container may be slower while Python's files
  are read from disk; not tested.
- **The warm-up is judged reasonable by the owner.** The intro is about 95 words, which takes a
  student roughly 25 to 30 s to read, several times the 4 to 5 s wake. The click time and whether
  step 1 opened on a drawn map were not recorded; this rests on the reading-time estimate and one
  fetch time, not on a timed round.

## Cold wake

`cold_wake.sh`-style timing from one client against production, three rounds: wait 130 s (past the
90 s idle timeout), time one request to `/public/lessons/sea-level?level=0`, then time it again.
Total time in seconds, first byte in brackets.

| Round | Cold (worker retired) | Warm (same level, cached) |
|---|---:|---:|
| 1 | 3.90 (3.81) | 0.30 (0.22) |
| 2 | 4.20 (4.10) | 0.19 (0.12) |
| 3 | 3.85 (3.72) | 0.20 (0.12) |
| Mean | **3.98** | 0.23 |

- A student who arrives after the worker has retired waits about **4 s** for the first map, and
  every later request is about 0.2 s, most of which is the network round trip. The three cold
  runs are within 0.35 s of each other.
- That is about 3.75 s more than a warm request. It covers starting the worker, importing the
  backend, loading the save from the volume, building the climate grid, and rendering level 0.
  The local figure in `docs/hosting.md` is 1.4 to 1.7 s, so Railway is about 2.4 times slower.
- Whether the worker really was asleep before each cold request was not checked (no session cookie
  was given to the script, so `/statusz` was not read). The 20-fold gap between cold and warm in
  every round says it was, but it is inferred.

## Not measured

- A worker that has run and retired, with `generation` 1 or more and `running: false`. The 48 MiB
  floor is a fresh container; a retired worker may leave page cache behind (the earlier readings
  showed 102 to 169 MiB).
- The timed intro round: click time and whether step 1 opened on a drawn map.
- The end state of the first worker after the level sweep, because it retired before the next reading.
- Whether the lesson-only figure holds when the worker is woken by the lesson alone, as opposed
  to inferred from one reading.

## Reproduce

Sign in as the owner, read `/statusz`, request `/public/lessons/sea-level?level=0`, read `/statusz`
again within 90 s (the worker retires after `MANTLE_BLOOM_IDLE_SECONDS`), and compare with
`railway metrics --service mantle-bloom --memory --json`. See `docs/hosting.md`.
