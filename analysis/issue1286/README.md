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

## Baseline capture and legacy v5 fixtures

Captured from the pinned baseline commit `80ddd1cd9a79f576eeb07afb1f8b13caea1994be` via:

```bash
PYTHONPATH="$BASELINE/backend" "$BASELINE/backend/.venv/bin/python" \
  "$ISSUE_ROOT/bin/debug/planet_earth_parity.py" \
  --backend-root "$BASELINE/backend" \
  --cohort smoke \
  --out "$CAPTURE/earth-baseline.json" \
  --write-legacy-fixtures "$CAPTURE/legacy-v5"
```

External capture directory: `~/mantle-bloom-captures/issue-1286/` (kept out of git).

| Artifact | SHA-256 | Notes |
|---|---|---|
| `earth-baseline.json` | `09be5605ec0ac3623d6542d098045635eaca42167213ff33cefcc778fe36cf46` | Smoke seed 11, 5 stages (`generation`, `step_1myr`, `step_2myr`, `reload_step_2myr`, `display_step_2myr`) |
| `legacy-v5/earth_current.mbworld` | `7a659e54bf052bbb57af7f3c1fb1d2ca16070d6916f8575e5531f0c963099cc2` | Retained 45×90 Earth climate (`available`) |
| `legacy-v5/star_3000_current.mbworld` | `59061d717a21e01315121d23f339041a54f54e2e7af95cd12b3875a2d79eda4e` | Retained 45×90 `star_temperature_k=3000` climate (`available`, legacy global forcing) |
| `legacy-v5/earth_pending.mbworld` | `943cd5cc0075361e55b9ce41cb39ddf395fe4e02ef165d7feb4d38126bd9fd15` | Stepped 1 Myr, `simulate_climate_biomes=True`, `discard_climate` (`pending`) |
| `legacy-v5/earth_disabled.mbworld` | `3b4daa66d8eb1f739dc536b179018a62569db6a7027f5f29b7d37ab40606740c` | `simulate_climate_biomes=False`, `discard_climate` (`off`) |
| `legacy-v5/manifest.json` | `4de1dfcfa943fa65a1cc68c57b076b7a238c942df5495271540b74c0fdfa8e09` | Fixture manifest and baseline 3000 K spectrum |
