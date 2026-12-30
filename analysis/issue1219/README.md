# Issue 1219: the "Three ways to melt rock" planet

The lesson's planet is **seed `20261225` stepped with plates only to 60 Myr** (node density 4, land fraction 0.3,
climate and fluid density 0.5, 1 Myr steps). The owner chose it on 2026-12-29 under #1466, after the pair-only jam
drag fix (#1457) changed plate motion and the old planet (`1789257378` at 120 Myr) no longer had a passing hotspot.
`approved_sites.json` holds the sites they approved; a rebuild that does not reproduce them installs nothing.

![The three guided sections at true scale](sections.png)

## Pilot

Every seed listed below was stepped with plates only and scored against the site rules in
`backend/app/lesson_melting_sections.py`, unchanged throughout. A save passes when each kind has a passing place.
The hotspot was the limiting kind: most plumes are too close to a plate boundary.

| Seed | Save points that pass (Myr) | Save points that fail (Myr) |
|---|---|---|
| `2095303944` (planned first) | none | 40, 60, 80 |
| `1789257378` | 80, 120 | 40, 60, 90, 100, 110 |
| `591453549` | none | 40, 60, 80 |
| `20261224` (added) | 80 | 40, 60 |
| `20261225` (added) | 40, 60, 80, 100, 120 | 90, 110 |

Peak memory stayed under 1.8 GB. A fresh 120-step run takes about 10 minutes on a 6-core, 8 GB machine.

Re-pilot on current `origin/main` after #1457 (#1466), with the site rules unchanged: the old planet
(`1789257378`, 120 Myr) failed all 34 live plumes against the hotspot rules, and `20261225` failed at 40 Myr
(0 passing hotspots) but passed at 60 Myr with 47 ridges, 17 trenches and 1 hotspot. The owner approved
`20261225` at 60 Myr for the lesson.

## The chosen planet's guided sites

| Place | Site | Model numbers |
|---|---|---|
| Ridge | `ridge-654` | opening 8.2 cm/yr, 1632 km long, plate base 21 km down at the axis |
| Trench | `trench-94` | closing 19.0 cm/yr; the sinking plate is 100 km down 105 km from the trench, 60 km thick; upper plate base 54 km there |
| Hotspot | `hotspot--89` | 0.039 km³ of lava a year, top 3.74 km below sea level, 1117 km from a front |

## Serving it

Measured through the local app: `GET /public/lessons/melting` returns 16,383 bytes (6,086 gzipped). No simulation
runs; a fresh hosted process answers it without importing numpy (`test_lesson_melting_routes.py`). The map picture
is 92 KB.

## Limits

- **The volcano is hard to see.** The model's hotspot is a low, wide bulge. None of the candidates looked
  different at true scale, so the page draws the volcano as a sketch and says so
  ([plan amendment](https://github.com/adubey/mantle-bloom/issues/1219#issuecomment-8059195300)).
- Plates-only stepping means no erosion. The lesson uses only ocean sites.
