# Issue #405: how much craton does trench attrition still remove?

A short check made to decide whether [#405](https://github.com/adubey/mantle-bloom/issues/405) and
[RFC 0002](../../rfc/abandoned/0002-craton-trench-attrition.md) still matter. It is **not** the
measurement #405 asked for: it has one seed and 50 Myr, and it does not record contact polarity.

- **Code:** `7045869b`.
- **Run:** `attrite_probe.py`, seed 7, default `generate_world`, 5 Myr steps, a read-only tap on
  `cratons.attrite`. The script was set up for seeds 7, 11 and 2024 to 200 Myr and was stopped
  after seed 7 reached 50 Myr. Raw rows are in `seed7.jsonl`.
- **Rerun:** `PYTHONPATH=backend backend/.venv/bin/python analysis/issue405/attrite_probe.py`

## Seed 7, 0–50 Myr

Starting craton: 3,824 M km³.

| Craton sink | M km³ |
|---|---|
| Rifting | 46.63 |
| Erosion | 37.42 |
| Plume decratonization | 29.68 |
| Collision reworking (all writers) | 4.42 |
| Subducted | 0.54 |

- The `attrite` tap (0.47 on continental hosts, 0.07 on oceanic) equals `subducted_m3`.
- Attrition is 0.46% of the 118.69 M km³ lost, or 0.28% of the starting craton per Gyr.
- **Not a like-for-like comparison:** [#403](../issue403/README.md) found 5.89% per Gyr on this
  seed over 0–1 Gyr. Its attrition rose with time (13.6 M km³ by 100 Myr, 52.3 by 200 Myr), so
  50 Myr does not establish today's long-run rate.
