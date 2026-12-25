# Issue 1219: the "Three ways to melt rock" planet

The lesson's planet is **seed `1789257378` stepped with plates only to 120 Myr** (node density 4, land fraction 0.3,
climate and fluid density 0.5, 1 Myr steps). The owner chose it from eight candidates on 2026-12-24.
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

## The chosen planet's guided sites

| Place | Site | Model numbers |
|---|---|---|
| Ridge | `ridge-37` | opening 5.0 cm/yr, 2248 km long, plate base 35 km down at the axis |
| Trench | `trench-92` | closing 5.9 cm/yr; the sinking plate is 100 km down 105 km from the trench, 44 km thick; upper plate base 56 km there |
| Hotspot | `hotspot-137` | 0.058 km³ of lava a year, top 3.12 km below sea level, 1596 km from a front |

## Serving it

Measured through the local app: `GET /public/lessons/melting` returns 16,473 bytes (6,074 gzipped), 13 ms on the first
request and 1.3 ms after. No simulation runs; a fresh hosted process answers it without importing numpy
(`test_lesson_melting_routes.py`). The map picture is 92 KB.

## Limits

- **The volcano is hard to see.** The model's hotspot is a low, wide bulge. None of the candidates looked
  different at true scale, so the page draws the volcano as a sketch and says so
  ([plan amendment](https://github.com/adubey/mantle-bloom/issues/1219#issuecomment-8059195300)).
- Plates-only stepping means no erosion. The lesson uses only ocean sites.
