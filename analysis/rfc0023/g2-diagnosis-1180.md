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

`f_seed`=0.30 (same 3 seeds, `--f-seed 0.30`) is worse on all three
(0.022 / 0.187 / 0.330 vs default 0.080 / 0.476 / 0.856): seeding more
trench length dilutes the seeded set with marginal fronts. Hm
cross-check passes in all runs (<=6.8e-15). `f_seed`=0.10 is also worse
on all three (0.000 / 0.093 / 0.239), so the default `f_seed`=0.20 sits
between two worse settings and seeding fraction is not the lever.
Warm-up strength triage (`warmup_k`=2, `warmup_tau_years`=100 Myr,
`--world-knobs`) is also worse on all three (0.000 / 0.073 / 0.331):
stronger exogenous flow disrupts the seeded trenches it was meant to
sustain. `L_sink`=400 km (`slab_l_sink_m`) is also worse on all three
(0.050 / 0.108 / 0.245).

**Sweep summary** (share at 100 Myr; 3 screening seeds, not a gate run):

| Setting | 106533960 | 604997962 | 870996356 |
|---|---|---|---|
| Default (`T_dead` 10, `f_seed` 0.20, warm-up k1/τ50, `L_sink` 250 km) | 0.080 | 0.476 | 0.856 |
| `T_dead` 20 Myr | 0.283 | 0.233 | 0.832 |
| `f_seed` 0.30 | 0.022 | 0.187 | 0.330 |
| `f_seed` 0.10 | 0.000 | 0.093 | 0.239 |
| Warm-up k2 / τ100 Myr | 0.000 | 0.073 | 0.331 |
| `L_sink` 400 km | 0.050 | 0.108 | 0.245 |

The default setting is best or near-best on every seed; no swept knob
reaches 0.50 on the two weak seeds. What killed them (fate probe, seed
106533960): merge lineage transfer and `T_dead` death dominate;
`jam_clock_years` was 0.0 in every sampled disappearance, so jams are
not the observed killer; a dedicated flow-divergence census was not run.

## Gate iteration 3: fallback rung 2 for initial slabs (screened, fails)

Implemented `slab_seed_all_candidates` (seed every oceanic down-going
candidate mature; RFC Phase 1 rung 2 for initial slabs) and screened A4
on the 10 development seeds at 200 Myr
(`~/mantle-bloom-captures/rfc0023/g2-rung2`):

- Persistence: 0/10 worlds >= 0.50 at 100 Myr (shares 0.000-0.264);
  median S2 0.207 / 0.356 / 0.374 at 100/150/200 Myr (gains over A0 of
  +0.014 / +0.162 / +0.099); median S1 ~0.46 at all judged times;
  two-sided ~0.000; ledgers close (Hm cross-check 1.1e-14, slab 9.5e-15).

Interpretation, with the owner's caveat recorded: rung 2 seeds far
beyond Earth's subduction share (`f_seed` 0.20 mirrors PB2002's 0.197),
and its S1 ~0.46 — nearly half the boundary pulling, against Earth's
0.197 and the gate's 0.10-0.30 band — shows the over-seeded world is a
different, unrealistic regime. Its failure therefore does **not**
falsify the survival mechanism at Earth-like seeding density, and it
does not pass as an adopted configuration either. The Earth-density
evidence stands on the fate probes above.

## Pull-memory rung 2: initiation resistance (screened, fails)

Implemented `slab_initiation_resistance` (off by default): one bounded
contact per active convergent front with `C < slab_l_init_m` (150 km) in
`quasistatic.solve_quasistatic_contacts`, capacity
`slab_r_peak_n_per_m (1 - C/L_init)` (2.5e12 N/m) on the attached or
older-floor candidate side — a force threshold, independent of step
length and of `contact_drag_multiplier`. Manufactured tests load a
virgin contact below/above capacity at 1 and 2 Myr formulations
(`test_torque.py`). Screened A4 on the 10 development seeds at 200 Myr
(`~/mantle-bloom-captures/rfc0023/g2-rung2-pull`):

- Persistence: 1/10 worlds >= 0.50 at 100 Myr — still fails.
- Median S2 vs default A4: 0.380 vs 0.328 at 100 Myr, 0.276 vs 0.392 at
  150 Myr, 0.428 vs 0.423 at 200 Myr — mixed, no sustained gain.
- Median S1 ~0.44-0.45 (still outside the 0.10-0.30 band, as in default
  A4); two-sided ~0.001; ledgers close (Hm 1.3e-14, slab 4.6e-15).

Both pre-authorized Phase 1 rungs now fail G2 screening at their
adopted settings, and the 3-iteration gate budget is spent. G2 remains
failed: no 20-seed run, no step check, and
`SLAB_MEMORY_FOR_NEW_WORLDS` stays `False`. The next step is an owner
decision on RFC 0023 (revise via `edit-rfc`, e.g. Phase 3 first per the
falsification rules, or accept a further iteration).

**Gate iteration 2 verdict so far: G2 still fails**
(`initial_slabs_persist_100`, plus S2/S1 criteria from iteration 1).
Remaining triage: `f_seed`=0.10, warm-up `tau_warm`/`k_warm`/`f_warm`,
then the Phase 1 fallback ladder in the RFC. The 20-seed A4 vs A0 run
and the `SLAB_MEMORY_FOR_NEW_WORLDS` flip wait for a setting that passes
persistence + S2 on the 10-seed ladder.

## Not yet done

- 20-seed A4 vs A0 and 5-seed 2 Myr step check (only after a triage setting
  passes persistence + S2 on the 10-seed ladder).
- `SLAB_MEMORY_FOR_NEW_WORLDS = True` flip (only once G2 passes).
- Held-out seeds in `heldout-seeds.json` were not used.

## MVP repair: sticky seeded slabs (persistence fixed, concentration not)

Knob `slab_sticky_initial_slabs` (off by default) makes two changes in
`contact_fronts`: a merged front keeps initial-slab lineage if any
same-side part was seeded, and a seeded attached side is exempt from
`T_dead` trench death. Both deviate from the RFC's current merge and
trench-death rules, so adoption needs an RFC amendment. Screened A4 on
the 10 development seeds at 200 Myr
(`analysis/rfc0023/g2-mvp-sticky-evaluation.json`):

- **Persistence passes**: 8/10 worlds >= 0.50 at 100 Myr (was 1/10);
  per-world shares 0.264-1.479 (shares > 1: sticky descendants lengthen).
- **Concentration still fails**: median S2 0.278 / 0.380 / 0.337 vs
  default A4 0.328 / 0.392 / 0.423 at 100/150/200 Myr (gains over A0
  below +0.15 at 100 and 200); S1 ~0.44-0.47 (band 0.10-0.30);
  fresh-only trench age 10.5-15 Myr (< 30); speed +51% over A0 at
  100 Myr. Ledgers close (Hm 1.1e-14, slab 7.9e-15).

Reading: keeping seeded slabs alive is necessary but not sufficient —
live seeded slabs pull, but pull still spreads over too much boundary
(S1) instead of concentrating (S2). The MVP is a keeper as the carrier
fix; claim 2 needs its own mechanism (the initiation-resistance rung
moved S2 at 100 Myr only). Combining sticky slabs with initiation
resistance is the obvious next experiment, followed by the 20-seed
gate run only if the 10-seed ladder passes S2 + S1 + persistence
together.

## MVP combo: sticky slabs plus initiation resistance (concentration still fails)

A4 on the 10 development seeds at 200 Myr with both
`slab_sticky_initial_slabs` and `slab_initiation_resistance` on
(`analysis/rfc0023/g2-mvp-combo-evaluation.json`; the run was
interrupted by a machine reboot after 1 seed and resumed with
`--resume`, so all 10 seeds are present):

- **Persistence passes**: 9/10 worlds >= 0.50 at 100 Myr (sticky alone
  was 8/10, default A4 1/10); per-world shares 0.320-1.650.
- **Concentration still fails**: median S2 0.322 / 0.312 / 0.369 at
  100/150/200 Myr, gains over A0 of +0.129 / +0.118 / +0.094 (gate
  needs >= +0.15 at each time, and S2 >= 0.35 at 100/150 Myr).
  S1 ~0.46 at all times (band 0.10-0.30); fresh-only trench age
  12.5-15 Myr (< 30); mean speed +47% / +51% / +54% over A0 (gate
  needs within 25%). Two-sided share ~0.000 and ledgers close
  (Hm 1.1e-14, slab 7.7e-15).

Reading: adding initiation resistance to sticky slabs keeps one more
world over the persistence line but does not concentrate pull; it
lowers S2 at 150 Myr relative to sticky alone (0.312 vs 0.380). No
10-seed setting so far passes persistence + S2 + S1 together, so
there is still no 20-seed gate run and
`SLAB_MEMORY_FOR_NEW_WORLDS` stays `False`. The next step remains an
owner decision on RFC 0023.

## MVP buoyancy onset: 3-seed screen (S1 unmoved, persistence holds)

Knob `slab_buoyancy_onset` (off by default, `56d2fae6`): a fresh front
attaches only to the older floor and only with >= 20 Myr of floor-age
contrast when both sides consume and are dated; equal-buoyancy
collisions book to inventory with no pull. Screened with sticky slabs
on the three weak seeds at 100 Myr
(`~/mantle-bloom-captures/rfc0023/g2-mvp-buoyancy-screen`): persistence
0.586 / 1.090 / 1.645 (all >= 0.50, vs sticky-only 0.753 / 1.479 /
1.437); S1 0.454 / 0.451 / 0.451 (vs 0.442 / 0.412 / 0.430 -- unmoved);
S2 0.477 / 0.276 / 0.506 (vs 0.459 / 0.436 / 0.116 -- up in two seeds).
Reading: fresh-onset gating does not set S1, which is dominated by
seeded and clear-contrast fronts; the 10-seed ladder decides S2.

## MVP buoyancy onset ladder: early S2 gain does not hold

A4 on the 10 development seeds at 200 Myr with
`slab_sticky_initial_slabs` + `slab_buoyancy_onset`
(`analysis/rfc0023/g2-mvp-buoyancy-evaluation.json`):

- **Persistence passes**: 9/10 worlds >= 0.50 at 100 Myr (sticky alone
  8/10, sticky + initiation 9/10). Ledgers close (Hm 1.1e-14, slab
  6.7e-15); two-sided share ~0.000.
- **Concentration still fails**: median S2 0.379 / 0.315 / 0.290 at
  100/150/200 Myr, gains over A0 of +0.186 / +0.121 / +0.015 against the
  20-seed A0 median (matched 10-seed `g2-mvp-buoyancy-evaluation.json`
  paired median `ΔS2` at 200 Myr is `-0.00136`; gate needs >= +0.15 at
  each time). The 100 Myr gain passes and then decays; the 200 Myr gain
  is near zero (slightly negative on the matched 10-seed cohort). S1
  0.451 / 0.455 / 0.440 (band 0.10-0.30, unmoved in every arm);
  fresh-only trench age 10-14.5 Myr (< 30); mean speed +42% / +31% /
  +47% over A0.

Reading: the buoyancy-onset hypothesis is not confirmed as the
concentration mechanism. Blocking equal-age fresh onsets buys an
early S2 gain, but the worlds diverge and the gain is gone by
200 Myr, and S1 never moves -- the pulling length is dominated by
seeded and clear-contrast fronts, not by equal-buoyancy onsets.
No 10-seed setting passes persistence + S2 + S1 together, so there
is still no 20-seed gate run and `SLAB_MEMORY_FOR_NEW_WORLDS` stays
`False`. The next step remains an owner decision on RFC 0023.
