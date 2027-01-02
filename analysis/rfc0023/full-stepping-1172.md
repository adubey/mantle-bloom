# Candidate 2 with and without full stepping (#1172)

**Run on:** 2027-01-01. **Code:** commit `5c2e9cb5`. **Arm:** Candidate 2, 50 Myr at 1 Myr steps. **Script:**
[`full_stepping_check.py`](full_stepping_check.py). **Values:** [`full-stepping-1172.json`](full-stepping-1172.json).
"Full" means `simulate_climate_biomes = True`.

## Five development seeds

S2 is the area share of plates with under 10% of their perimeter pulled.

| Seed | S2 full | S2 plates-only | Full minus plates-only |
|---|---|---|---|
| 106533960 | 0.632 | 0.464 | +0.168 |
| 1097624328 | 0.822 | 0.331 | +0.492 |
| 1397817354 | 0.906 | 0.920 | -0.013 |
| 1629738962 | 0.483 | 0.482 | 0.000 |
| 591453549 | 0.563 | 0.471 | +0.092 |

The median difference is +0.092 and three of five are within 0.10. The differences are not consistent in direction.
Single worlds also move by -0.14 to +0.57 in S2 when only the step length changes
([`step-check-1172.md`](step-check-1172.md)), so one world cannot show a full-stepping effect.

## Depth caps lifted in the two worlds with the largest difference

| Seed | All caps on | Lake and sea depth caps off | Ice cap raised from 5 km to 20 km |
|---|---|---|---|
| 106533960 | +0.168 | +0.048 | +0.184 |
| 1097624328 | +0.492 | +0.532 | +0.428 |

These are one run each. Any change sends a world down a different history, so they neither show nor rule out that a cap
causes the difference. The lake and sea run set the two Python constants at run time. The ice run rebuilt the Rust
extension in a separate worktree with `GLACIER_MAX_DEPTH_M = 20000`.

## Model warnings

In full stepping the ice-cap, lake depth-cap and "no route to a margin" warnings appear on most steps. Some logged
volumes are implausibly large (the lake figure is gross). This has not been investigated.
