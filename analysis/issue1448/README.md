# Versioned Earth inputs for water and ice

The [registry](../../bin/lesson_earth_inputs.json) keeps one raw ETOPO Earth
and two settlements. Version IDs include the evidence for preparation.
The two scenario builders read the selected bytes without generating another
Earth. [Registration and rollback](../../docs/lessons.md#versioned-earth-inputs)
describe the build commands.

## Qualification

The common raw Earth (`6da8103f`, generated at `8163c426`) uses seed 1,
66 plates and node and climate densities of 4. The ice experiment keeps
the [original 4,200-year settlement](../issue1436/README.md). The water lesson
uses a new 3,500-year settlement of the same raw bytes at `426659ac`.
Both histories record every 100 years, a fixed bed, no ice clipping and
the 1% settlement rule. The preparation fingerprints record the original
ice builder's input fingerprint at `8163c426` and the water engine fingerprint
at `426659ac` respectively. The water fingerprint at that revision covered
the settlement script, solver and native code. Both are historical records.

The table compares the liquid lakes in the settled map with the baseline
scenario's closing lake stock, including lake ice. The denominator is the closing
stock. The [builder](../../backend/app/lesson_water_map.py) checks this and
glacier water separately against a 2% limit. The five sunlight scenarios ran
at `426659ac` with their default settings. Volumes are rounded to km³.

| Settled SHA-256 prefix | Model years | Map lake volume | Closing lake stock | Absolute gap | Result |
|---|---:|---:|---:|---:|---|
| `52e4c0c4` | 6,100 | 1,219,810 | 1,087,680 | 12.15% | Rejected |
| `7ea85105` | 4,200 | 961,196 | 974,631 | 1.38% | Passed |
| `0c03fcb6` | 3,500 | 963,993 | 980,308 | 1.66% | Passed |

The [#1220 archive](../issue1220/README.md) passed with its original engine.
It differs from both the later committed water source (`6a868b42`) and the ice
lesson's Earth. The pilot on the archive passed the guided ocean comparison but
failed the lake check. The sign of the difference rules out omitted floating
lake ice as the sole explanation. The pilot does not isolate a hydrology change.
The archive stays in B2 and the new registry includes only the qualified inputs.

The water experiment on the 3,500-year Earth gives an ocean residence time of
2,606 years at baseline and 2,184 years at +4% sunlight. The other settlement
gives 2,606 and 2,185 years. Both pass the 5% guided change criterion.
The separate candidate build using the ice lesson's version reproduced the
independent pilot's entire map and all five scenarios exactly.

## Promotion and rollback

On the refreshed baseline at `b4eff590`, water used `etopo-7f23a166aad74341`
and ice used `etopo-bc79cf1097b12d40`. The raw sea-level pin selected the same
raw file independently. The offline release build consumed exactly three
objects after a fresh, credentialed `--fetch-only` into an empty cache.
A separate offline `--only sea-level` installed the raw file alone.

After setup, set `D` to a private directory and `CACHE` to the verified cache.
Run one simulation at a time after checking compute capacity.

```sh
PY=backend/.venv/bin/python
ID=etopo-bc79cf1097b12d40
"$PY" bin/debug/regenerate_lesson_worlds.py --only earth --candidate "$ID" --out-dir "$D/trial" --cache-dir "$CACHE"
```

For the trial, change only `pins.earth` in the registry and copy the trial's
`data/water_lesson.json` and `public/water-lesson/planet-earth.png` to their
corresponding locations in `backend/app/data` and `frontend/public/water-lesson`.
The read-only replay used the promoted files. It reproduced the map and numbers.

```sh
python3 bin/check_lesson_data.py
(cd frontend && node --import tsx --test tests/waterPictures.test.ts)
"$PY" bin/debug/verify_lesson_data.py earth --save "$D/trial/saves/earth/$ID/earth-etopo2022-settled.bloom"
```

| Check | Baseline | Water promoted | After rollback |
|---|---|---|---|
| Water content fingerprint | `b0617b140603` | `14215ec1d4fd` | `b0617b140603` |
| Ice dataset SHA-256 | `f9560b3e16a1` | `f9560b3e16a1` | `f9560b3e16a1` |
| Made-up water dataset SHA-256 | `22d5d256896f` | `22d5d256896f` | `22d5d256896f` |

Both planet pictures matched the pixels painted from the selected datasets
during promotion and after rollback. Restoring the three original files from
the saved baseline restored all three SHA-256s. The ice, melting and made-up
datasets, melting JPEG and made-up PNG kept their full SHA-256s throughout.
The preflight passed in all three states. These prefixes identify the trial,
since a later engine refresh also records a different build revision.

## Recheck after the engine update

After merging main, the targeted command below refreshed both Earth lessons,
the made-up planet and the raw sea-level file from the offline cache. A separate
ice replay reproduced the maps and the paired sea-level gaps of +0.63084 m
at 100 years and +0.56147 m at 250 years.

```sh
"$PY" bin/debug/regenerate_lesson_worlds.py --cache-dir "$CACHE" \
  --only earth --only ice-sea --only made_up --only sea-level
```

The full release command had regenerated all targets before the engine update.
On the updated branch, the same command stopped before installation. At 60 Myr
on seed 20261225 the melting builder reported `no hotspot passes the site rules`.
The original approved save (`dcb9b9d384ce`) still reproduced the selected sites,
picture and measurements. The only change to that lesson compared with
`5fb70432` is its successful verification record. This does not fix regeneration
from the melting seed. The release harness continues to require that check.

An independent `--only melting` run on unmodified main at `5fb70432`
failed at the same step. Of 27 candidates, 23 were too close to a plate
boundary, three lacked relief on both sides and one was off ocean crust.
This is a recurrence of the failure described in
[#1466](https://github.com/adubey/mantle-bloom/issues/1466) on a different seed.
