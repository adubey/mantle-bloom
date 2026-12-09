# #1199 — what drives uplift in the /range model

Reproduce: `backend/.venv/bin/python analysis/issue1199/profile.py` (~85 s, 2 km grid, seed 1,
20 mm/yr, default controls), then plot with `plot.py` (needs matplotlib). `profile.png` is the figure.

## Which geometry drives uplift

`Collision.thickening()` (`range_tectonics.py`) builds one crust-addition profile per column from
exactly two fault-referenced terms, then scales it by along-strike factors:

| Term | Geometry | Share |
|---|---|---|
| Wedge | cosine bump centred on the **suture** `suture_y`; half-width 0.65·W south, 0.35·W north | 80% |
| Frontal thrust | Gaussian (1/e half-width 15 km) at `front_y() = suture_y − 0.85·0.65·W + front_wiggle` | 20% |
| `thrusts`, `strength` | smooth along-strike multipliers (thrust-sheet shares, lateral escape) | total conserved |

So uplift is a function of signed distance to the suture and to the frontal thrust, not of the
suture alone. There are **no intermediate thrusts**: between the two, the wedge is a smooth
cosine, with no discrete fault positions. `W` grows as sqrt(W0² + k·shortening), so the front
migrates south with the wedge (covered by a unit test).

## Profile (figure)

Column-averaged elevation against distance from each fault, at 2/5/10/20 Myr:

- The foothill step sits on the frontal-thrust trace (right panel, x = 0): about +1 km
  against 0.2–0.4 km of foreland, at every snapshot, so the front tracks the thrust as the
  wedge widens (W 144 → 314 km).
- The crest sits on the suture (left panel, x ≈ 0): 3.1 km column-mean at 2 Myr, falling to
  2.2 km by 20 Myr as the ceiling spreading flattens it into a plateau. Individual peaks reach
  5.4–6.0 km (`max_m`). The pro side (south) is a ramp, and the retro side falls off faster,
  as in a Himalaya-type asymmetric belt.
- Against an approximate Himalaya section (MFT 0.5 km, Lesser Himalaya ~2 km at 50 km,
  crest 5–5.5 km at 100–150 km, plateau ~4.8 km; read from memory, indicative only) the shape
  agrees: a foothill step, then a ramp to a crest ~100 km behind the front. Column averaging
  and the lack of a distinct plateau (the model has no thick-crust interior beyond the
  ceiling) make the model's mean crest lower; this is a sanity check, not a calibration.

## Conclusion

Uplift is tied to the fault geometry that exists in the model (suture + frontal thrust); it is
not suture-only. The weakness is that the intermediate thrusts of a real belt are not
represented, so there is nothing more to draw. No model change is proposed, so no replay A/B or
RFC is needed. If intermediate thrust traces are wanted, that is a model change (new uplift
terms) for a separate issue.
