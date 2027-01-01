# Sediment amounts at 10 kyr steps (#304, #1471)

Principles 3 (integrate over long steps), 4 (area), 5 (physical units) and 9 (validate).
The erosion step moved far more rock at 10 kyr than Earth does. The measure that shows it is
the net flux from land to sea, with each process's volume beside it.

Earth references, order of magnitude: about 19 Gt/yr of river sediment
([Milliman & Farnsworth](https://www.semanticscholar.org/paper/River-Discharge-to-the-Coastal-Ocean:-A-Global-Milliman-Farnsworth/82e30eeacaa76e29989bab70b0c90d8c11b3470a))
plus glacial supply (Greenland's marine-terminating glaciers, about 1.3 ± 0.8 Gt/yr,
[Andresen et al. 2024](https://www.ncbi.nlm.nih.gov/pmc/articles/PMC10864362/)), roughly
8–10 km³/yr of rock; land lowering about 50–60 m/Myr. No global figure for sea-floor
reworking was found.

## Causes

- **Coasts.** A cliff's own retreat rate (400–900 m/Myr) applied to every node within 200 m
  of sea level, shelves and plains included.
- **Sea floor.** Erosion grew with any slope above zero, so abyssal plains eroded, and at
  10 kyr steps the loose cover was stripped again every step.
- **Glaciers.** The Cook et al. abrasion fit comes mostly from fast mountain glaciers; under
  whole ice sheets it abraded at about 1,100 m/Myr.
- **Long steps.** One solve moves a load once, so sediment dropped on land waits a whole step.

## Results

Earth save (`earth-etopo-v2.bloom`, SHA-256 `c6d1eef6…fb758a`), 1 Myr of coupled steps,
density 4. Before is `593b2184` (main plus budget keys). One run per cell.

| Metric | Before 10 kyr | After 10 kyr | After 100 kyr | Before 1 Myr | After 1 Myr |
|---|---:|---:|---:|---:|---:|
| Net land to sea (km³/yr) | 13.8 | 7.6 | 7.1 | 5.3 | 6.1 |
| Land bedrock lowering (m/Myr) | 120 | 73 | 69 | 106 | 66 |
| Glacier erosion (km³/yr) | 14.3 | 4.8 | 5.1 | 5.7 | 4.6 |
| Submarine and coastal, gross (km³/yr) | 205 | 19.7 | 16.2 | 57 | 13.6 |
| Landslides, gross (km³/yr) | 2.65 | 2.50 | 1.61 | 0.94 | 1.24 |
| Net gain below 1,000 m depth (km³/yr) | 7.5 | 3.9 | 3.2 | 3.6 | 2.7 |
| Seconds per step | 8.4 | 8.0 | 16.8 | 80 | 107 |

Peak RSS stayed under 1.9 GB. Timings ran beside other jobs.

A second world, seed 982386171 (`seed982386171-10k-unity.bloom`, SHA-256 `9dae15a1…81517`),
0.5 Myr at 10 kyr:

| Metric | Before | After |
|---|---:|---:|
| Net land to sea (km³/yr) | 5.5 | 5.3 |
| Land bedrock lowering (m/Myr) | 37 | 32 |
| Glacier erosion (km³/yr) | 6.7 | 2.2 |
| Submarine and coastal, gross (km³/yr) | 178 | 9.9 |
| Net gain below 1,000 m depth (km³/yr) | 5.5 | 5.3 |

On this world the sea-floor churn falls 18-fold but the deep ocean still gains almost as fast,
so this change should not be expected to fix the basin shallowing in #1488.

## What still depends on step length

Landslide removal does: see #1471, which this does not resolve. Its drop limit and
point-sampled earthquake boost are unchanged. Steps over 200 kyr are now solved in substeps
(`MAX_EROSION_SUBSTEP_YEARS`), which raised the 1 Myr land-to-sea flux from 4.3 to 6.1 km³/yr
for 20% more time. Ten 100 kyr substeps gave 6.5 for 44% more.

## Limits

Land lowering remains above the Earth range. No young generated world, no run longer than
1 Myr and no tectonic-timescale check of submarine ranges, which the stable slope now brakes
less.

## Reproduce

```bash
cd backend
.venv/bin/python ../bin/debug/measure_sediment_rates.py SAVE --years 10000 --steps 100
```
