# Planetary inputs and the affected-test graph (#1372)

Removing the type-only `planet → world` import took six modules out of the
largest import cycle. The other five were `hydroclimate.biomes`,
`hydroclimate.climate_moisture`, `hydroclimate.climate_wind`,
`hydroclimate.hydrology_seasonal` and `hydroclimate.ocean`. The selector
still sees `planet → hydroclimate.insolation`. That module has no application
dependencies. No other application edge changed.

| Measure | Base `b65af81f51` | With #1372 |
|---|---:|---:|
| Application imports | 942 | 941 |
| Largest mutually reachable group, modules | 57 | 51 |
| Test files selected for a change to `planet` | 134 | 134 |
| `plates` | 134 | 125 |
| `world` | 134 | 125 |
| `hydroclimate.climate` | 134 | 125 |
| `hydroclimate.hydrology` | 134 | 125 |
| `render_image` | 29 | 29 |

Both trees contain 177 application modules and 198 test files. The group
size matches the projection in #1371. The new base includes
`planet_transition`, `saved_fields` and an extra test file compared with
the original projection. The selector walks from a changed
module to its importers. A change to `world` no longer reaches tests via
`planet`, while the callers of `planet` still depend on it. These counts
measure dependency coverage and say nothing about elapsed time.

## Reproduction

Run in the base and issue worktrees.

```sh
backend/.venv/bin/python bin/debug/affected_test_graph.py --modules planet plates world hydroclimate.climate hydroclimate.hydrology render_image
backend/.venv/bin/python - <<'PY'
import sys
sys.path.insert(0, "bin/debug")
from affected_test_graph import Graph, REPO_ROOT
graph = Graph(REPO_ROOT)
print(sum(map(len, graph.deps.values())), sorted(graph.deps["planet"]))
PY
```

## Calculation parity

All 72 top-level functions in `backend/app/planet.py` have identical Python
syntax trees after removing argument and return annotations. This comparison
includes default arguments and decorators. The 18 fields returned by
`ClimateForcing.from_world` matched exactly across checkouts for two
seed-1 inputs, Earth defaults and a 48-hour day with an 8,000 km radius,
12 m/s² gravity, 800 ppm CO₂ in composition mode and a 4,600 K star.
The second input also used 25,000 elapsed years, a 4,000-year last step,
3° wobble, 0.12 eccentricity, two moons, 1.25 times the water inventory
and a 15 m sea level. No generation or stepping was needed.

Use the [syntax tree check in the reviewed plan](https://github.com/adubey/mantle-bloom/issues/1372#issuecomment-8114199588)
with the base worktree at `b65af81f51`. To check the saved forcing values,
run the following in each worktree. Compare both lines in order, Earth first.

```sh
PYTHONPATH=backend backend/.venv/bin/python - <<'PY'
from dataclasses import asdict
from hashlib import sha256
import json
from app.hydroclimate.climate import ClimateForcing
from app.world import World

custom = dict(
    planet_radius_km=8000.0, surface_gravity_m_s2=12.0, day_length_hours=48.0,
    atmosphere_mode="composition", co2_ppm=800.0, star_temperature_k=4600.0,
    elapsed_years=25000.0, last_step_years=4000.0, obliquity_wobble_deg=3.0,
    eccentricity=0.12, moon_count=2, water_inventory_multiplier=1.25, sea_level_m=15.0,
)
for options in ({}, custom):
    snapshot = asdict(ClimateForcing.from_world(World(seed=1, **options)))
    print(len(snapshot), sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest())
PY
```

Both runs printed the same field counts and SHA-256 digests.

```text
18 caf87c258a24ef5b85185883055e268cc7d5ea75073fa1a1ad6ad8feb6400315
18 8324e3394b8e539d9fe5696727dfa883c929b5e9cb7273189cf1b00f0f83953a
```
