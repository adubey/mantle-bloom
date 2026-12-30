# Rifting and thin-shell diagnostic scripts

These offline diagnostics support RFC 0010's Gate 2 assessment of local loading and lithosphere
capacity. Gate 2 is closed for the connected-source, single-plate diagnostic. Its capacity results
are conditional scenarios; they do not select a production rupture threshold or validate coupled
neighbor stresses. See the [RFC](../../rfc/0010-rifts-follow-weak-lithosphere.md) and
[issue 487 findings](../../analysis/issue487/README.md).

Run scripts from the repository root with the worktree's `backend/.venv/bin/python`. Several tools
replay a full world and use substantial memory, so follow the
[`compute-budget` skill](../../.agents/skills/compute-budget/SKILL.md) before starting one. Keep full saves and captures in scratch space; the compact outputs and findings belong
in `analysis/issue487/`. Each script's module docstring gives its complete usage and arguments.

### `compare_rift_runs.py`, `profile_rift_pass.py`, `score_rift_screen.py`

Rift-pass cost and the quiet-plate screen (#1419). `compare_rift_runs.py` steps one save under a given tree and
records a digest and timings per step, so two trees or settings can be compared to the bit. `profile_rift_pass.py`
profiles the pass on a frozen save, and `score_rift_screen.py` records the screen's score beside the load ratio.
Findings are in [analysis/issue1419/rifts](../../analysis/issue1419/rifts/README.md).

### `audit_gate2_assumption_basis.py`

Calculates independent input-scale quantities for heat flow, strain rate, pore pressure and the
reference frictional K0 limit. It writes `gate2-assumption-basis.json`; it does not read event loads
or fit assumptions to old rift outcomes.

```bash
python3 bin/debug/audit_gate2_assumption_basis.py \
    --output analysis/issue487/gate2-assumption-basis.json
```

### `benchmark_gate2_coupled_shell.py`

Checks a manufactured two-region curved shell with a shared interface. The audit compares global
force and torque balance, interface reactions and recovered extensional resultants. It validates
the stated numerical benchmark, not a geological contact or finite-slip law.

### `calibrate_gate2_capacity.py`

Compares named column-capacity scenarios with published lithosphere strength scales and the matched
replay loads. The literature comparisons are order-of-magnitude checks with different spatial and
physical definitions; this is not a fit to legacy split locations or a calibrated global strength
field.

### `diagnose_gate2_column_envelope.py`

Computes brittle Mohr–Coulomb normal-fault strength and temperature/rate-dependent ductile flow
stress through representative lithosphere columns, then integrates the weaker additional strength
with depth. It reports a scenario envelope for missing local temperature, fluid, composition,
strain-rate, friction and background-stress state. It is a diagnostic rheology model, not production
rheology.

### `replay_gate2_assumption_screen.py`

Post-processes captured Gate 1 node loads without another world replay. It crosses the reference
stress, dry/wet mantle rheology and two pore-pressure profiles; its output records scenarios,
classification changes and input hashes. The near-critical K0 case is derived from the reference
friction angle and is a limiting sensitivity, not a measured stress estimate or probability bound.

### `replay_gate2_capacity.py`

Replays seeds 7, 11 and 2024 against the pinned Gate 1 source with diagnostic helpers overlaid. It
checks that candidate identities match Gate 1, builds a shell load for each craton-crossing event,
and compares physical column scenarios with a labeled phenomenological capacity alternative. The
capacity scores do not feed back into the replay. Follow the compute-budget skill before each seed, and
check the output's baseline count-match fields before interpreting results.

### `replay_gate2_coupled_event.py`

Replays one event for a source plate and its dominant force-contributing neighbor, then compares
pair-level stress under current contact loads and a bonded solve without the pair's mutual contact
drag. It also reports force/torque closure and rigid-mode projection sensitivity. These cases are
mechanical sensitivity probes, not a validated interface law or physical coupled-stress prediction.

### `sensitivity_gate2_capacity.py`

Re-scores captured node loads over one-factor-at-a-time capacity alternatives. It varies the
assumptions recorded in the script and compares each result against the same load samples. The
result is a sensitivity study, not a joint uncertainty distribution or fitted rupture label.

### `validate_thin_shell_plate_meshes.py`

Builds representative meshes from generated plates and checks clipping/coverage, manufactured
loads on the original curved mesh and a shallow-cap mapping, localized and paired clamp sensitivity,
and an independent spherical-shell solution. Its capacity response sweep checks a phenomenological
rule's behavior only; the chosen values are not physical strength estimates.

### `probe_rift_settings.py`

Looks for active, passive, rollback and transtension rift settings, routes a craton-free rift from
each site, and compares it with the great circle through that site. Read-only. `--saves` surveys
snapshots. `--seed` is RFC 0010 Gate D1: one fresh world with production topology unchanged, detecting
just before topology, merging boundary fragments into fronts and tracking them until they persist
for 2 Myr. `--no-detect` is its control arm, whose `fingerprint` must match. `--summarize` builds the
gate tables from the per-seed reports.

```bash
PYTHONPATH=backend backend/.venv/bin/python bin/debug/probe_rift_settings.py \
    --saves <a.mbworld> <b.mbworld> --out /tmp/rift-settings.json --image-dir /tmp/rift-images
PYTHONPATH=backend backend/.venv/bin/python bin/debug/probe_rift_settings.py \
    --seed <n> --myr 200 --step-myr 1 --out <seed.json> --save-dir <private-dir>
PYTHONPATH=backend backend/.venv/bin/python bin/debug/probe_rift_settings.py \
    --summarize <a.json> <b.json> <c.json> --out analysis/rfc0010/gate-d1.json
```

### `probe_age_polarity.py`

Runs the `probe_rift_settings.py` census on one seed and records why ocean-ocean age verdicts stay
undecided and why frozen verdicts reverse. Read-only; its fingerprint matches the census.

```bash
PYTHONPATH=backend backend/.venv/bin/python bin/debug/probe_age_polarity.py <seed> <out.json>
```

### RFC 0018 runtime profile (issue 848)

`rebuild_rfc0018_mass_balanced.py` rebuilds the lost frozen candidate generator and prior from the written spec
and checks every candidate against the recorded probe output on the 20 G0 snapshots (all 812 match).

`study_rfc0018_skip_predictors.py` runs the rebuilt generator on every split opportunity of a checkpoint, records
plate-level features available before any eigensolve, and reports the best zero-false-negative threshold per
feature with leave-one-world-out scoring.

`measure_rfc0018_fit_iterations.py` reruns the rebuilt generator with the refinement-pass cap lowered and
compares partitions, validity and `P_break` with the 8-pass reference.

Three scripts divide the cost of RFC 0018's candidate search on a mature world. `generate_issue848_world.py`
generates a cratons-first world with synthetic-history relief and steps it plates-only
(`simulate_climate_biomes` off: about 1.7 s per Myr instead of about 385 s) saving checkpoints.
`profile_rfc0018_candidate_search.py` loads a checkpoint, loads the G0 prototype's candidate search (weak seed edges, not the later frozen mass-balanced generator) by path from
`origin/codex/issue-797-evidence-rfc0018-g0` (`bin/debug/measure_rfc0018_g0.py`, not on `main`), wraps timers
around its helpers and measures every split opportunity for the inverse and direct-cost mappings. Each row
records when the plate last ran `_open_rift`, the rift-candidate marker proxy. `summarize_rfc0018_profile.py`
reduces the rows to compact JSON. Timers overlap and add overhead, so the numbers divide cost and are not G3
runtime evidence. Findings: [issue 848](../../analysis/issue848/README.md).

```bash
backend/.venv/bin/python bin/debug/generate_issue848_world.py --out <private-dir>
backend/.venv/bin/python bin/debug/profile_rfc0018_candidate_search.py \
    --save <private-dir>/world_100myr.mbworld --g0-script <measure_rfc0018_g0.py> --out <private-dir>/profile.jsonl
backend/.venv/bin/python bin/debug/summarize_rfc0018_profile.py <private-dir>/profile.jsonl analysis/issue848/profile-summary.json
```

### RFC 0018 D0 load calibration (issue 797)

`rift_damage_prototype.py` is the offline prototype of RFC 0018's 2026-11-14 damage-band method that its gates
use. It is not production code. It builds the cheap directional load tensor (signed basal-drag differences
scaled by `L_drag`; slab forces as tension and ridge push and contact as compression, spread by an
exponential kernel of length `L_pull`) in each node's thin-shell tangent basis. It also holds the path-normal
ligament rule. `calibrate_rift_load_proxy.py` runs D0: manufactured sign cases on a real plate mesh, a ligament
case, and a grid fit of `L_pull` and `L_drag` against `thin_shell.solve_thin_shell` on every plate of the
development worlds. It then reports D0's frozen criteria. Findings: [issue 797](../../analysis/issue797/README.md).

```bash
backend/.venv/bin/python bin/debug/calibrate_rift_load_proxy.py --snapshots <rfc0018-g0-snapshots> \
    --seeds <seed> ... --saves <a.mbworld> ... --out analysis/issue797/d0-load-calibration.json
```

### Rift load maps against RFC 0018 cuts (issue 876)

`compare_rift_load_maps.py` builds two extensional-load maps for every split opportunity before any eigensolve:
a drag map (pull-apart rate of mantle flow against the plate's rigid motion, over rock-only resistance; no solve)
and a shell map (the `thin_shell` incremental extensional resultant under the full per-node force field, over the
issue 487 yield-envelope column capacity; one sparse solve per plate). It then runs the rebuilt RFC 0018 generator
and scores how well each map separates valid cuts and positive breakup probability. It reuses helpers from
`replay_gate2_capacity.py`, `rebuild_rfc0018_mass_balanced.py` and `study_rfc0018_skip_predictors.py`.
Findings: [issue 876](../../analysis/issue876/README.md).

```bash
backend/.venv/bin/python bin/debug/compare_rift_load_maps.py --g0-script <measure_rfc0018_g0.py> \
    --snapshots <rfc0018-g0-snapshots> --seeds <seed> ... --saves <a.mbworld> ... \
    --out analysis/issue876/load-maps.json --rows <private-dir>/load-map-rows.jsonl
```

### Scoring the rift-line method on D1's targets (issue 888)

These scripts score the production rift-line split method (`World.split_method = "rift_lines"`,
`app/rift_damage.py`) on the ten scored development targets in RFC 0018.

- `run_rift_lines_d1.py` generates one development world, steps it plates-only at 1 Myr, and records every split.
  `--params` becomes `World.rift_line_params`, `--world-knobs` sets other world attributes (the contact brake, for
  example), and `--split-method great_circle` gives the great-circle control rate on the same world.
- `rift_line_recorder.py` follows each strained patch (cells with `rift_strain >= eps_cand`) from step to step as a
  rift candidate, and scores the pooled candidates and split events. The scoring rules are in its docstring.
- `run_rift_lines_arms.py` runs every (arm, seed) pair of an arms file, a few at a time, and resumes where it
  stopped. Follow the compute-budget skill first and count the whole queue as one run.
- `score_rift_lines.py` pools each arm's worlds, scores it against the great-circle arm's rate, and ranks the arms.

A held-out or reserve seed of the G2 preregistration is refused. Findings: [issue 888](../../analysis/issue888/rift-lines-baseline/README.md).

```bash
backend/.venv/bin/python bin/debug/run_rift_lines_arms.py --arms analysis/issue888/rift-lines-baseline/arms.json \
    --out ~/mantle-bloom-captures/issue888/rift-lines-baseline --jobs 3
backend/.venv/bin/python bin/debug/score_rift_lines.py --runs ~/mantle-bloom-captures/issue888/rift-lines-baseline \
    --out analysis/issue888/rift-lines-baseline/scores.json
```
