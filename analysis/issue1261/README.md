# Issue #1261 — Complete Boundaries as First-Class Simulation Objects (RFC 0023 Stage A, Slab Pull Paused)

## Pre-registration

**Baseline control:** Detached `origin/main` worktree at commit `919cb7ee` (`worktrees/issue-1261-baseline`).
**Experiment branch:** `gemini/issue-1261-persistent-boundaries` (`03a9456e` for Stage B1 bit-identity; `5fa8a228` for Stage B2+B3 full migration).

### Runs and Expected Effects

1. **Stage B1 Flag-Off Bit-Identity (`seed=591453549`, 20 steps × 1 Myr, `node_density=1.0`, plates-only):**
   - Command: `backend/.venv/bin/python bin/debug/g1_fronts_eval.py --mode fingerprint --seed 591453549 --steps 20 --out <scratch-fp>`
   - **Primary metric:** Authoritative world SHA-256 across all plates' `cell_keys`, `frame`, `omega`, `elevation`, `crustal_thickness_m`, `mantle_lithosphere_thickness_m`.
   - **Expected direction & threshold:** Exact bit-identity (`sha256_B1 == sha256_baseline`), because unconditional `ContactFront` construction/matching/re-homing with slab memory paused must not alter authoritative simulation state.

2. **Density-4 Overhead & Build Cost (`node_density=4.0`, 3 dev seeds from `analysis/issue958/development-seeds.json`, 10 steps × 1 Myr, plates-only):**
   - Command: `backend/.venv/bin/python bin/debug/g1_fronts_eval.py --mode density4 --out <scratch-d4>` plus paired `step_world` wall-clock timing on `919cb7ee` vs `5fa8a228`.
   - **Primary metric:** Paired step-time delta (%) and front `build_cost_share_median`.
   - **Decision threshold:** Step-time overhead `<= +2.0%` and `build_cost_share_median < 0.02`.

3. **Replay A/B against `origin/main` (`attribute_hm_ratchet.py`, 5.0 Myr, 5.0 Myr checkpoint):**
   - *Amendment (recorded prior to branch arm):* Originally preregistered at `20.0 Myr`; the 20 Myr baseline arm (`919cb7ee`) flushed a complete 50-step (`5.0 Myr`, `t = 72.4 Myr`) checkpoint in `9,820 s` (`6,263 s` step runtime under external load) and reached `8h 18m` before step 100 (`~22h+` projected for two 200-step arms). Aborted at `8h 18m`, retained the `5.0 Myr` baseline checkpoint (50 steps), and trimmed the branch arm to `--myr 5.0 --checkpoint-myr 5.0` (paired full-physics comparison at `t = 72.4 Myr`).
   - Save: `<local-save>` (`mantle-bloom-seed443034896-67400000y.bloom`, SHA-256 `f0159205445a9a550bb04b45dac97ab11bbfb1b26245b29253f32c86a290f20a`).
   - Command:
     ```bash
     PYTHONPATH=backend backend/.venv/bin/python bin/debug/attribute_hm_ratchet.py \
       "<local-save>" --myr 5.0 --checkpoint-myr 5.0 --out <scratch-output>
     ```
   - **Primary metrics & expectation:**
     - Land / emergent continental area (`emergent_continental_area_km2`, `land_fraction`): expected small/neutral movement within ±2% variability (front-smoothed `front_normal` & `front_length_m` affect ridge push, contact drag/blocking, boundary closing rates, and merge closing test, while paused slab pull/drag stay raw and bit-identical).
     - Mantle-lithosphere & crust ledgers (`hm_total_m3`, `continental_material_m3`), unattributed Hm fraction, and cap saturation: expected near-parity (`|Δ| <= 2%`).
     - Wall-clock runtime & peak RSS (flagging baseline concurrent `stress` load and supplemented by an idle paired timing comparison).

4. **Multi-seed 200 Myr Tectonic A/B (first 5 seeds from `analysis/issue958/development-seeds.json`, 200 steps × 1 Myr, `node_density=1.0`, plates-only):**
   - **Primary metrics:** Paired 200 Myr delta (`origin/main` `919cb7ee` vs `HEAD`) across land/continental area, mean `Hc`/`Hm`, plate count, unified `ContactFront` coverage (`>= 0.95`), polarized fronts, paused `slab_ledger` residual (`0.0`), and zero errors/invariants violated.

---

## Results

Persistent `ContactFront`s and unified `CollisionPolarity` now run unconditionally on every world with paused slab pull: Stage B1 (measured at intermediate commit `03a9456e` before Stage B2/B3 consumer migration) is bit-identical to `origin/main` (`919cb7ee`), density-4 step time increases by only `+0.84%` across 3 dev seeds (well below `+2.0%`), post-review-fix G1 build-cost share stays `< 0.02` (`0.0189` median), and both the 5-seed × 200 Myr plates-only comparison (`+0.65%` land fraction, `-0.10%` emergent continental area, `0.0` paused slab-ledger residual, `-8.4%` runtime) and the 5.0 Myr full-physics replay (`-1.50%` land area at 72.4 Myr) run cleanly without conservation drift. Replacing grid-biased `raw_boundary_node_length_m` with `front_boundary_node_length_m` restores oblique boundary arc lengths (`~1.00x` great-circle circumference vs `~0.57x–0.92x` raw), increasing uncalibrated contact drag by ~30%, which reduces 200 Myr plate count from `70.2` to `52.4` (`-25.4%`) and raises mean continental `Hc` (`+3.1%`) and mean `Hm` (`+2.2%`).

Compact numbers are stored in [summary.json](summary.json).

### Scorecard Table

| Metric (units) | Control (`origin/main` @ `919cb7ee`) | Experiment (post-review `HEAD` / B1 @ `03a9456e`) | Δ | Variability / Noise | Gate / Target | Status |
|---|---:|---:|---:|---|---|---|
| Stage B1 authoritative SHA-256 (`03a9456e` vs `919cb7ee`, `seed=591453549`, 20×1 Myr) | `b84be9aa...` | `b84be9aa...` | exact match (`0`) | deterministic | bit-identical | `PASS` |
| Density-4 total step time (3 seeds × 10×1 Myr, idle, at `184e4ae2`) | `91.36 s` (`3.045 s/step`) | `92.13 s` (`3.071 s/step`) | `+0.84%` (`-1.13%` to `+2.92%`) | `~1–2%` wall jitter | `<= +2.0%` | `PASS` |
| Density-4 G1 front build cost share (`3 seeds`, post-fix `HEAD`) | — | `0.0189` median (`0.0176–0.0193`) | — | — | `< 0.02` | `PASS` |
| Density-4 G1 band-node coverage / identity / max ledger residual (post-fix `HEAD`) | — | `0.9984` / `0.9808` / `3.24e-15` | — | — | `>= 0.95` / `>= 0.95` / `<= 1e-9` | `PASS` |
| 200 Myr plates-only `land_frac` (5 dev seeds, post-fix `HEAD`) | `0.3060` (`0.2243–0.3921`) | `0.3080` (`0.2324–0.4053`) | `+0.0020` (`+0.65%`) | `~±0.02` trajectory spread | parity | `PASS` |
| 200 Myr plates-only `cont_frac` (5 dev seeds, post-fix `HEAD`) | `0.3893` | `0.3830` | `-0.0063` (`-1.62%`) | `~±0.02` | parity | `PASS` |
| 200 Myr plates-only emergent continental area (M km², post-fix `HEAD`) | `154.70` | `154.54` | `-0.15` (`-0.10%`) | trajectory spread | parity | `PASS` |
| 200 Myr plates-only plate count (5 dev seeds, post-fix `HEAD`) | `70.2` (`65–80`) | `52.4` (`47–63`) | `-17.8` (`-25.4%`) | see physics note below | tracked | `Δ (documented)` |
| 200 Myr plates-only mean continental `Hc` / global `Hm` (km, post-fix `HEAD`) | `50.05` / `59.66` | `51.63` / `61.00` | `+3.15%` / `+2.24%` | slower drift / longer convergence | tracked | `Δ (documented)` |
| 200 Myr plates-only active unified `ContactFront`s (post-fix `HEAD`) | `0` (legacy `26–64`) | `209–267` (`19–67` polarized, legacy removed) | unified | — | active + `legacy=None` | `PASS` |
| 200 Myr plates-only paused `slab_ledger` residual (post-fix `HEAD`) | `0.0` | `0.0` | `0.0` | exact | `0.0` | `PASS` |
| 200 Myr plates-only mean runtime across 5 seeds (s, post-fix `HEAD`) | `393.4 s` | `360.5 s` | `-8.38%` | run variance | `<= +2.0%` | `PASS` |
| 5.0 Myr replay land area (`t=72.4 Myr`, M km², pre-fix `184e4ae2`) | `48.36` | `47.64` | `-1.50%` | ±2% run spread | secondary parity (`\|Δ\| <= 2%`) | `PASS` |
| 5.0 Myr replay continental area / `hm_volume_all_km3` / unattributed Hm (`184e4ae2`) | `297.38` / `4.2263` / `0.0` | `296.83` / `4.2248` / `0.0` | `-0.19%` / `-0.04%` / `0.0` | ±2% | closed (`<= 1e-3`) | `PASS` |

### Notes, Noise Caveat, and Discarded Runs

- **Aborted 20.0 Myr run (`origin/main` baseline):** The initial 200-step (`20.0 Myr`) `attribute_hm_ratchet.py` run on `mantle-bloom-seed443034896-67400000y.bloom` ran concurrently with external `stress` processes (PIDs `66123–66125`), flushed steps 1–50 (`5.0 Myr`, `6,263.2 s` step time / `9,820 s` wall clock) at `t = 72.4 Myr`, and had not yet reached step 100 at `8h 18m` elapsed. That run was cancelled and superseded by the pre-registered `5.0 Myr` amendment (`1d3f290c`), retaining the completed 50-step baseline checkpoint for comparison against the `5.0 Myr` branch run (`5,888.8 s` step time, `5,889 s` wall clock alone, `1,949.5 MB` peak RSS). Because baseline steps 1–50 experienced concurrent `stress` load while branch steps 1–50 ran alone, idle runtime comparison is taken from the paired density-4 (`+0.84%`) and 5-seed × 200 Myr (`-8.38%`) runs rather than the `5.0 Myr` wall clock.
- **Physics interpretation (plate count & thickness shifts):** With slab pull paused (`_raw_closing_rad_per_yr` / `raw_boundary_node_length_m` unchanged), switching ridge push, contact drag, blocked collision normals, `classify_boundary_nodes`, and live `0.4`-spacing collision closing rates onto smoothed `ContactFront` normals and front-normalized segment lengths preserves conservation (`0.0` unattributed Hm). On great-circle tests (`equator` and `(1,1,1)` tilted boundaries), `raw_boundary_node_length_m` under-counts oblique boundary lengths (`0.570x–0.924x` of `2πR`), whereas `front_boundary_node_length_m` recovers `0.967x–1.008x`. Without recalibrating `CONTACT_RESISTANCE_N_PER_M` in Stage A, integrated contact drag increases by ~30%, which slows plates modestly (`3.5–7.4 cm/yr` over 200 Myr), lowers velocity-divergence rift splits (`52.4` vs `70.2` plates at 200 Myr), and increases mean continental `Hc` (`+3.15%`) and `Hm` (`+2.24%`) while preserving emergent continental area (`-0.10%`).
- **PR #1266 peer-review follow-up fixes:** Re-ran `density4` (`G1` build cost `0.0189 < 0.02`) and the `5 × 200 Myr` `flow4-brake0.5` plates-only benchmark after landing fixes for `_match_pair` / `_resolve_conflict_chunk` ID and polarity ownership, `attach_fronts_to_inputs` / `torque.py` live-opponent guards, in-band-only `front_length_m` normalization, symmetric `contact_jam_factor`, one-sided empty `rehome_topology`, `ensure_fronts` `slab_step` preservation, and legacy `collision_polarity_frame.polarity` + `slab_ribbons` migration.
