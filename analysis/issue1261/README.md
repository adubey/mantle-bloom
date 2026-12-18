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

*Results and Scorecard Table appended below after executing all arms sequentially.*
