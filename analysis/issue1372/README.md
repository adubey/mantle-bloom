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
