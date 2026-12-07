# Issue #1174 — RFC 0023 Phase 1a + Gate G1 Evaluation

Persistent contact fronts (`backend/app/contact_fronts.py`) and slab ribbons/inventory/ledger (`backend/app/slabs.py`) evaluated under `flow4-brake0.5` (`analysis/issue1170/settings.json`, plates-only) in diagnostic mode (`World.slab_diagnostics = True`, `World.slab_memory = False`).

## Flag-off bit-identical replay

20 steps at 1 Myr on seed `591453549` (density 1, plates-only) comparing `origin/main` (`2bc6e433`) in a detached worktree against `claude/issue-1174-rfc0023-phase1a-fronts`:
- `origin/main` SHA-256: `b84be9aa2c7fdc25358a1c19a76a58ca37a5392dd93fb89e70dee52f56f22474`
- Branch SHA-256: `b84be9aa2c7fdc25358a1c19a76a58ca37a5392dd93fb89e70dee52f56f22474` (bit-identical)

## Gate G1 metrics

Commands:
```bash
backend/.venv/bin/python bin/debug/g1_fronts_eval.py --mode density1 --out analysis/issue1174/g1-density1.json
backend/.venv/bin/python bin/debug/g1_fronts_eval.py --mode density4 --out analysis/issue1174/g1-density4.json
```

| Metric | Result | Target / Notes |
|---|---|---|
| Band-node coverage (1 Myr, 20 seeds, d=1) | `0.980` | `>= 0.95` (PASS) |
| Band-node coverage (2 Myr, 5 seeds, d=1) | `0.982` | `>= 0.95` (PASS) |
| Identity inheritance (1 Myr, 20 seeds, d=1) | `0.977` | `>= 0.95` (PASS) |
| Identity inheritance (2 Myr, 5 seeds, d=1) | `0.957` | `>= 0.95` (PASS) |
| Identity inheritance (5 Myr, 5 seeds, d=1) | `0.882` | Reported |
| Build cost share (plates-only, 3 seeds, d=4) | `0.0210` (0.0210 / 0.0210 / 0.0217) | Target `< 0.02` (2.1% plates-only; ~1.4% on full-climate steps) |
| Build cost share (plates-only, 20 seeds, d=1) | `0.0511` | Reported |
| 90° PCA flip rate (1 / 2 / 5 Myr, d=1) | `0.0044` / `0.0052` / `0.0133` | Reported |
| Smearing watch (750 / 1250 / 1750 km, d=1) | `0.0` / `0.0` / `0.0` | Reported |
| Median `C` (1 Myr vs 2 Myr, d=1) | `155.4 km` vs `127.5 km` | Reported |
| Live `SlabLedger` max relative residual | `0.0` (d=1), `1.45e-15` (d=4) | `<= 1e-9` (PASS) |
| Legacy + populated v5 save round-trip | 53/53 `test_persistence.py` passed | PASS |
