# Issue #1316 — Arc and hotspot volcano markers A/B parity & density check

## Setup

- Save: `melting-lesson.bloom` (`74cc83be702702e95742801ecc21ce26f5fb6d7cd26f29cf36f24d5f4418e486`)
- Baseline: detached `origin/main` worktree at `7d377e33`
- Branch: `gemini/issue-1316-volcano-markers` (Milestone 1, Round 1 fixes)
- Horizon: 20 steps × 1 Myr (20 Myr), climate disabled (`simulate_climate_biomes = False`).
  (Note: run at 20 × 1 Myr rather than 200 × 100 kyr to stay within local compute time on an 8 GB host; both runs cover the same 20 Myr horizon with 600+ topology bumps and both producers active.)
- Script: `bin/debug/volcano_marker_parity.py`
- Compared after **every step** (0–20):
  - `surface_parity.state_hash(..., exclude=("volcano_marker",))` on branch vs `state_hash` on baseline
  - `cell_keys_digest`, `plates` (`plate_id`, `node_count`, `topology_revision`)
  - `plume_count`, `plume_heads_emplaced`, `plume_digest` (id, position, `head_remaining_m3`, `tail_flux_m3_per_yr`, `tail_end_years`)
  - `pending_magma`, `pending_magma_digest`, `event_count`
  - All 7 ledgers: `continental_material_ledger`, `craton_ledger`, `buoyant_crust_ledger`, `mobile_cover_ledger`, `hm_source_sink_ledger`, `orogenic_relief_budget`, `slab_ledger` (serialized via `dataclasses.asdict`)
  - Per-source marker additions (`arc_added`, `tail_added`) via spy wrappers on `_mark_arc_volcanoes` and `_mark_hotspot_tail`

## Results

| Split method | Steps | Topology bumps | Step-0 markers | Final markers | Arc+ | Tail+ | Marked cont. area | Physical parity | Base wall (s) | Branch wall (s) | Peak RSS (base/branch MB) |
|---|---:|---:|---:|---:|---:|---:|---:|---|---:|---:|---:|
| `great_circle` | 20 | 712 | 0 | 813 | 591 | 340 | 1.12% (gate ≤ 3%) | PASS (0 diffs) | 110.02 | 123.83 | 864.0 / 877.0 |
| `rift_lines` | 20 | 634 | 0 | 740 | 549 | 313 | 1.01% (gate ≤ 3%) | PASS (0 diffs) | 123.66 | 166.10 | 846.6 / 820.7 |

Wall-time note: the branch arm also ran Python per-step spy wrappers, and single-run variance on this 8 GB host was large (baseline `great_circle` moved from 165.67 s in run 1 to 110.02 s in run 2, and `rift_lines` moved from 138.77 s to 123.66 s). Peak RSS stayed essentially identical.

Every step (0–20) matched identically across `state_hash`, `cell_keys_digest`, `plates`, plumes, pending magma, event count, and all 7 ledgers for both split methods.
