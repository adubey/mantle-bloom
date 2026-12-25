# Issue #1286 — Per-surface spectral albedo, vegetation productivity, and CO₂/composition atmosphere

Follow-up refinement target from [RFC 0025](../../rfc/0025-planet-parameters.md) (tracking issue #1283).

## Baseline and protocol

- **Pinned baseline commit:** `80ddd1cd9a79f576eeb07afb1f8b13caea1994be` (`origin/main` at branch start)
- **Implementation plan:** Posted on issue #1286 (v2) after independent plan reviews from Claude Opus 5.5 and Gemini Neon.
- **Primary invariant (A0):** Bit-identical Earth simulation against the pinned baseline at every milestone (M1–M5), covering generation, 1 Myr step, and reload/display 2 Myr continuation across climate, terrain, water, soil, glacier, lake-ice, and meltwater fields.

## Calibration decisions (provisional, pending M5 probe evidence)

| Surface | Short-band albedo (<700 nm) | Long-band albedo (≥700 nm) | Notes |
|---|---:|---:|---|
| Ground | 0.20 | 0.30 | Initial effective model coefficient |
| Vegetation | 0.10 | 0.45 | Initial effective model coefficient |
| Ocean | 0.07 | 0.05 | Initial effective model coefficient |
| Snow | 0.85 | 0.55 | Inherited from RFC 0025 absorbed fractions (`0.15`, `0.45`) |
| Exposed ice | 0.55 | 0.30 | Initial effective model coefficient |

- **Material gain bounds:** Removed RFC 0025's `[0.75, 1.25]` clamp on new material gains so all five star anchors (2500–15000 K) and moderate solar-star edits remain distinguishable. Thermal factor `F_s` keeps `[0.35, 1.6]`; melt gains use defensive `[0.0, 3.5]`.
- **CO₂ greenhouse anchor:** `k_τ = 0.025` per doubling (Planck-only ~1.10474 K per doubling at 288 K, no water-vapor feedback). Reference composition is `400 ppm` and `background_pressure_bar = 1.0128447 bar` (`P_eff = 1.01325 bar`, `τ_eff = 0.62`, `p_CO2 = 0.0004053 bar`).
- **Vegetation productivity:** Post-clip `clip(P_earth * L(q) * C(r), 0, 1)` using 400–700 nm PAR and bounded CO₂ fertilization (`±0.3` asymptotes, floor `0.7`).
