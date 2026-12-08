# RFC 0023 G2 diagnosis (#1180, gate iteration 2)

Design principles: #6 (account for material through every process) for the Hm
check; #8 / #10 for initial-slab persistence over 200 Myr histories.

Probes: `/tmp/probe1180.py`, `/tmp/probe1180b.py`, `/tmp/probe1180c.py`
(seed 106533960, A4, `flow4-brake0.5`, 1 Myr steps, this branch).

## `hm_ledger_closure: false` — evaluator measured the wrong identity

- The runner gated on live-Hm inventory closure
  (`inventory == opening + sources - sinks` to 1e-9). `hm_ledger` carries a
  signed residual by design (`phase_budget_diagnostics.build_report`), and an
  A0 control (no slab memory) already leaks 2.3e-5 relative in 60 Myr,
  growing at topology events. No arm can pass that gate; A0's baseline was
  hard-coded to 0.0 in the evaluator.
- The RFC's measurable Hm identity is its cross-check (RFC 0023
  §Conservation): routed subduction equals `hm_ledger`'s
  `oceanic_and_deep_subduction` sink in the same `debug_diagnostics` run.
  Measured on seed 106533960 A4 every 10 Myr to 110 Myr: agreement to
  ~1e-13 relative (e.g. routed 2.4330774358280786e19 m3 vs sink
  2.433077435828075e19 m3 at 110 Myr). The live slab identity also holds
  (`max_slab_ledger_relative_residual` ~1e-15 in all arms).
- Fix: `bin/debug/g2_slab_eval.py` now records
  `max_hm_crosscheck_relative_residual` (`_hm_crosscheck_residual`) and
  `hm_ledger_closure` gates on it at 1e-9. Old per-seed JSONs lack the field
  and fail closed, so G2 runs must be re-recorded, not re-aggregated.

## `initial_slabs_persist_100: false` — model behaviour, not a lineage bug

Per-seed A4 pulling share at 100 Myr (10-seed run): median 0.124, only
1/10 worlds >= 0.50 (gate: >= 15/20). Fate tracking of the 28 seeded fronts
in seed 106533960 (share 0.92 at 10 Myr -> 0.08 at 100 Myr) shows loss by
the RFC's own mechanisms, in roughly this order:

1. **Merge lineage transfer.** When chunks re-bucket, the merged front takes
   lineage from its longest attached part (RFC Phase 1a, as built in
   `_merge_contributing_parts`). Seeded chunks merged into longer
   non-seeded fronts lose `initial_slab_*` while still attached with
   `C > 0` (observed at steps 2, 6, 10, 12, 18 in the probe).
2. **`T_dead` trench death.** Seeded fronts that consume nothing for
   10 Myr detach and clear (three seeded fronts at exactly step 10 in the
   probe, via `commit_deform_pass`). Re-attachment later starts a fresh,
   non-initial front.
3. **Pair loss / topology.** Fronts whose plate pair disappears or is
   re-homed onto one plate are retired with their ribbon detached.

No code path drops the initial flag outside these rules, so persistence is
a tuning/rung question for gate iteration 2 (RFC sweep ranges: `T_dead`
5-20 Myr, `f_seed` 0.10-0.30, `L_sink` 150-400 km, warm-up
`tau_warm` 20-100 Myr / `k_warm` 0.5-2 / `f_warm` 0.15-0.55 rad), not a
manufactured-test failure. First triage knob: `T_dead` (below).

## Triage: `T_dead` 20 Myr (top of RFC range)

Command (3 seeds spanning the default-run range, A4, 100 Myr):

```bash
backend/.venv/bin/python bin/debug/g2_slab_eval.py run --arm A4 \
  --settings analysis/issue1170/settings.json --setting flow4-brake0.5 \
  --seed <seed> --years 100 --step-myr 1 \
  --world-knobs '{"slab_t_dead_years": 20000000.0}' \
  --out ~/mantle-bloom-captures/rfc0023/g2-triage-tdead20/<seed>.json
```

| Seed | Default share @100 Myr | `T_dead`=20 Myr share @100 Myr | hm cross-check |
|---|---|---|---|
| 106533960 | 0.080 | 0.283 | 3.7e-15 (pass) |
| 604997962 | 0.476 | 0.233 | 9.8e-15 (pass) |
| 870996356 | 0.856 | 0.832 | 2.9e-15 (pass) |

`T_dead`=20 Myr does not fix persistence: it helps seed 106533960
(0.080 -> 0.283, still < 0.50), hurts 604997962 (0.476 -> 0.233), and
leaves 870996356 ~unchanged (0.856 -> 0.832). World-to-world divergence
dominates the knob, consistent with merge lineage transfer (not silence)
being the main loss path. Hm cross-check passes in all three runs.

**Gate iteration 2 verdict: G2 still fails** (`initial_slabs_persist_100`,
plus S2/S1 criteria from iteration 1). Next triage candidates in RFC
range order: `f_seed` (0.10-0.30), warm-up `tau_warm`/`k_warm`/`f_warm`,
then the Phase 1 fallback ladder in the RFC. The 20-seed A4 vs A0 run
and the `SLAB_MEMORY_FOR_NEW_WORLDS` flip wait for a setting that passes
persistence + S2 on the 10-seed ladder.

## Not yet done

- 20-seed A4 vs A0 and 5-seed 2 Myr step check (only after a triage setting
  passes persistence + S2 on the 10-seed ladder).
- `SLAB_MEMORY_FOR_NEW_WORLDS = True` flip (only once G2 passes).
- Held-out seeds in `heldout-seeds.json` were not used.
