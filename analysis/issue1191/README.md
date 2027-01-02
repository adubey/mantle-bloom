# Present-day Köppen map against observations (#1191, part 4)

See also [plate reconstructions and Earth motion](plates.md), [Pangaea at 200 Ma](pangaea200.md), [Atlantic opening](atlantic.md), [continental drift at 21 ages](ages.md), [guided breakup](beam.md), [the full 200 Myr search](beam200.md), [the earlier sketch](pangaea.md) and the [model comparison page](../../docs/model-comparisons.md).

Mantle-Bloom's Biome view puts **24.4 %** of reference land in the exact Köppen class. World Orogen
reports 48.1 %. Two things stand out: the classifier reaches only 55.8 % even on observed annual
climate, and the modelled rain leaves 41 % of land under 50 mm a year against 7 % observed.

Definitions were fixed in #1191 before scoring. Numbers are in [koppen.json](koppen.json).

## Run

- Code: `main` at `1382559d`. Save: `earth-etopo2022.bloom`
  (SHA-256 `a707bbd6ab0f07d61fede1350f67f6723fffd6af18d2e5bf8b4b1dd8c49a25b7`), node and climate
  density 4, t = 0, climate recomputed.
- Reference: Beck et al. 2023, 1991-2020, CC BY 4.0, [figshare 21789074](https://doi.org/10.6084/m9.figshare.21789074).
  Not committed.
- About 17 s and 1.2 GB. Command: see the docstring of `bin/debug/koppen_score.py`.

## Scores

| Map | Exact | Major group | Near |
|---|---|---|---|
| Mantle-Bloom, Biome view | 24.4 % | 47.7 % | 58.5 % |
| Mantle-Bloom, climate grid | 19.1 % | 44.9 % | 55.5 % |
| One class everywhere | 14.4 % | 28.5 % | 31.6 % |
| Best class per 5° latitude band (uses the answers) | 50.4 % | 70.8 % | 78.0 % |
| World Orogen, from its own report | 48.1 % | not re-run | not re-run |

Skipping the moisture-recycling spin-up changes the Biome view by 0.1 point. The spin-up settles
into a 0.5 % alternation in land rain, just above the script's stopping tolerance.

## Where the error comes from

Mantle-Bloom's classifier on 1° annual fields:

| Temperature | Rain | Exact |
|---|---|---|
| Observed | Observed | 55.8 % |
| Modelled | Observed | 34.3 % |
| Observed | Modelled | 33.5 % |
| Modelled | Modelled | 18.2 % |

- **Classifier.** With observed annual temperature and rain, it still misses 44 % of land. It
  synthesizes monthly values from latitude and distance inland (`biomes.py`).
- **Rain.** Land mean 709 mm against 799 mm, but RMSE 1,404 mm and correlation 0.42. Cold desert
  covers 32 % of land against 3 % observed.
- **Temperature.** RMSE 10.2 °C on the climate grid, or 5.5 °C (bias -3.0 °C) without Antarctica
  and Greenland. The climate grid takes elevation from bedrock, so ice sheets read far too warm
  there. The Biome view applies its own ice-surface temperature.

Observed-field arms use 1° coastlines and no ice-surface correction, so they are not an exact
decomposition of the Biome view's score.

## Limits of the comparison with World Orogen

- Its figure is from its `plans/CLIMATE_REBUILD_REPORT.md` and was not reproduced.
- It runs on its own heightmap, and its climate settings were tuned on this score.
- Its report gives about 88 % as the ceiling with observed monthly data.
- One world, one build. Earth at t = 0 says nothing about other geographies.
