"""Optimize simulation parameters without paying a full history per arm (#1306).

Ask-tell Bayesian optimization (or a random / successive-halving baseline) over
the tunable parameters (A) against an objective (B), evaluated from shared
trunks built per seed or from provided worlds (C), under fixed controls (D):

    python3 bin/debug/run_optimize.py --params rain_erosion,glacier_erosion \\
        --objective land_fraction --target 0.29 --budget 24 --workers 8

    python3 bin/debug/run_optimize.py --params solar_multiplier --mode replay \\
        --objective ice_cap_fraction --budget 16 --workers 8

Trunks cost one baseline run per seed and are reused across every arm and every
resume; identical arms are deduplicated by content hash before submission.
``--check-divergence`` runs one fresh-vs-forked twin first and prints the stat
gaps they imply: nonzero by design (the twins share a seed, not a history),
informing the trunk-length tradeoff rather than gating it.
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from multiprocessing import get_context
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from opt_lib import (  # noqa: E402
    OBJECTIVES,
    Controls,
    add_opt_args,
    build_parameter_space,
    divergence,
    evaluate_arm_job,
    evaluate_fork,
    evaluate_fresh,
    load_or_build_trunk,
    reset_rotation_rates,
)

from app.optimize import AskTellOptimizer, EvaluationCache, SuccessiveHalving  # noqa: E402
from app import persistence  # noqa: E402
from app.world import step_world  # noqa: E402

DEFAULT_OUT = Path(__file__).resolve().parent / "results" / "opt_results.jsonl"


def parse_args(argv=None) -> argparse.Namespace:
    """CLI for the (A)-(D) harness inputs plus strategy and budget."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    add_opt_args(parser)
    parser.add_argument("--objective", default="land_fraction", choices=sorted(OBJECTIVES))
    parser.add_argument("--target", type=float, default=0.29)
    parser.add_argument("--worlds", default="", help="comma-separated .mbworld trunks (C), else --seeds are built")
    parser.add_argument("--budget", type=int, default=24, help="total evaluation arms (config x seed)")
    parser.add_argument("--batch", type=int, default=2, help="configs proposed per ask-tell round")
    parser.add_argument("--n-init", type=int, default=8, help="seeded LHS configs before the GP takes over")
    parser.add_argument("--strategy", default="gp-ei", choices=("gp-ei", "random", "halving"))
    parser.add_argument("--mode", default="exact", choices=("exact", "replay"))
    parser.add_argument("--eta", type=int, default=3, help="halving promotion divisor")
    parser.add_argument("--seed", type=int, default=0, help="optimizer RNG seed (reproducible proposals)")
    parser.add_argument("--check-divergence", action="store_true")
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    return parser.parse_args(argv)


def load_trunks(args: argparse.Namespace, controls: Controls, out_dir: Path) -> dict[int, bytes]:
    """One trunk per seed: provided worlds as-is (stepped up only if young), else built."""
    if args.worlds:
        trunks = {}
        for path in [Path(p) for p in args.worlds.split(",")]:
            world = persistence.load_world_bytes(path.read_bytes())
            if world.elapsed_years < controls.trunk_years:
                reset_rotation_rates()
                years = controls.trunk_years - world.elapsed_years
                while years > 0:
                    step = min(controls.step_years, years)
                    step_world(world, years=step)
                    years -= step
            trunks[int(world.seed)] = persistence.save_world_bytes(world)
        return trunks
    seeds = [int(s) for s in args.seeds.split(",")]
    return {seed: load_or_build_trunk(seed, controls, out_dir) for seed in seeds}


def run_arms(payloads: list[dict], cache: EvaluationCache, out: Path, workers: int) -> list[dict]:
    """Log fresh arms as they finish and return all records in payload order."""
    # optimize_gp groups contiguous seed arms by proposal, including cache hits (#1459).
    records: dict[int, dict] = {}
    pending = []
    for i, payload in enumerate(payloads):
        found, value = cache.lookup(payload["key"])
        if found:
            records[i] = {"cached": True, "objective_value": value, **payload_meta(payload)}
        else:
            pending.append(i)
    if pending:
        out.parent.mkdir(parents=True, exist_ok=True)
        with ProcessPoolExecutor(mp_context=get_context("spawn"), max_workers=workers) as pool:
            futures = {pool.submit(evaluate_arm_job, payloads[i]): i for i in pending}
            for future in as_completed(futures):
                i = futures[future]
                payload = payloads[i]
                try:
                    record = future.result()
                except Exception as exc:  # noqa: BLE001 -- keep the batch alive past one bad arm
                    record = {"objective_value": None, "error": repr(exc), **payload_meta(payload)}
                cache.store(payload["key"], record.get("objective_value"))
                with out.open("a") as handle:
                    handle.write(json.dumps(_jsonable(record)) + "\n")
                records[i] = record
    return [records[i] for i in range(len(payloads))]


def payload_meta(payload: dict) -> dict:
    """Small identifying fields echoed onto cached records."""
    return {
        "seed": payload["seed"],
        "values": payload["values"],
        "fidelity_years": payload["fidelity"],
        "mode": payload["mode"],
        "objective": payload["objective"][0],
    }


def _jsonable(record: dict) -> dict:
    """JSON-safe copy of an arm record (numpy scalars are not)."""
    clean = {}
    for key, value in record.items():
        if isinstance(value, bytes):
            continue
        try:
            json.dumps(value)
            clean[key] = value
        except TypeError:
            clean[key] = float(value)
    return clean


def config_value(records: list[dict]) -> float | None:
    """Mean objective over a config's seed arms (None when every arm failed)."""
    values = [r["objective_value"] for r in records if r.get("objective_value") is not None]
    if not values:
        return None
    return float(sum(values) / len(values))


def make_payload(trunks, seed, values, kinds, mode, fidelity, controls, objective, cache_key_extra="") -> dict:
    """One picklable arm: cache key covers params, seed, fidelity, controls."""
    key = EvaluationCache.key(values, seed, fidelity, controls.digest() + cache_key_extra)
    return {
        "key": key,
        "trunk": trunks[seed],
        "seed": seed,
        "values": dict(values),
        "kinds": dict(kinds),
        "mode": mode,
        "fidelity": fidelity,
        "controls": {
            "step_years": controls.step_years,
            "node_density": controls.node_density,
            "trunk_years": controls.trunk_years,
            "horizon_years": controls.horizon_years,
        },
        "objective": list(objective),
    }


def check_divergence(seed: int, kinds: dict, controls: Controls, values: dict, out_dir: Path) -> dict[str, float]:
    """Fresh-vs-forked twin at the given values; gaps quantify the trunk tradeoff."""
    trunk = load_or_build_trunk(seed, controls, out_dir)
    fresh = evaluate_fresh(seed, values, kinds, controls.horizon_years, controls)
    forked = evaluate_fork(trunk, seed, values, kinds, controls.horizon_years, controls)
    return divergence(fresh, forked)


def optimize_gp(space, kinds, trunks, seeds, controls, args, cache) -> list[tuple[list[float], float | None]]:
    """Ask-tell loop: seeded LHS init, then GP-EI batches until the budget runs out."""
    import numpy as np  # noqa: E402

    opt = AskTellOptimizer(space, seed=args.seed, n_init=args.n_init)
    history = []
    spent = 0
    while spent < args.budget:
        remaining_configs = max(1, -(-(args.budget - spent) // max(1, len(seeds))))
        units = opt.ask(min(args.batch, remaining_configs))
        natives = space.from_unit_matrix(units)
        payloads = []
        for row in natives:
            values = {p.name: float(v) for p, v in zip(space.params, row)}
            fidelity = controls.horizon_years if args.mode == "exact" else controls.trunk_years
            payloads.extend(
                make_payload(trunks, seed, values, kinds, args.mode, fidelity, controls, (args.objective, args.target))
                for seed in seeds
            )
        records = run_arms(payloads, cache, args.out, args.workers)
        by_config: dict[int, list[dict]] = {}
        for i, record in enumerate(records):
            by_config.setdefault(i // len(seeds), []).append(record)
        for i, unit in enumerate(units):
            mean = config_value(by_config[i])
            opt.tell(np.atleast_2d(unit)[0], mean)
            history.append((list(natives[i]), mean))
        spent += len(payloads)
    return history


def optimize_random(space, kinds, trunks, seeds, controls, args, cache) -> list[tuple[list[float], float | None]]:
    """Baseline: one seeded LHS design, no surrogate."""
    import numpy as np  # noqa: E402

    rng = np.random.default_rng(0)
    n_configs = max(1, args.budget // max(1, len(seeds)))
    natives = space.from_unit_matrix(space.sample_lhs(n_configs, rng))
    history = []
    for row in natives:
        values = {p.name: float(v) for p, v in zip(space.params, row)}
        fidelity = controls.horizon_years if args.mode == "exact" else controls.trunk_years
        payloads = [
            make_payload(trunks, seed, values, kinds, args.mode, fidelity, controls, (args.objective, args.target))
            for seed in seeds
        ]
        history.append((list(row), config_value(run_arms(payloads, cache, args.out, args.workers))))
    return history


def optimize_halving(space, kinds, trunks, seeds, controls, args, cache) -> list[tuple[list[float], float | None]]:
    """Baseline: random configs promoted through short-to-full horizons."""
    import numpy as np  # noqa: E402

    if args.mode == "replay":
        # Replay scores fixed topography: fidelity rungs would recompute the
        # identical answer, so every config is evaluated exactly once.
        return optimize_random(space, kinds, trunks, seeds, controls, args, cache)
    rungs = [controls.trunk_years, (controls.trunk_years + controls.horizon_years) / 2.0, controls.horizon_years]
    ledger = SuccessiveHalving(rungs, eta=args.eta)
    rng = np.random.default_rng(1)
    natives = space.from_unit_matrix(space.sample_lhs(max(args.eta**2, 9), rng))
    alive = list(range(len(natives)))
    history: list[tuple[list[float], float | None]] = []
    for rung in range(len(rungs)):
        rung_results = {}
        for i in alive:
            values = {p.name: float(v) for p, v in zip(space.params, natives[i])}
            payloads = [
                make_payload(
                    trunks, seed, values, kinds, args.mode, ledger.rung_horizon(rung),
                    controls, (args.objective, args.target),
                )
                for seed in seeds
            ]
            mean = config_value(run_arms(payloads, cache, args.out, args.workers))
            rung_results[i] = mean if mean is not None else float("inf")
            history.append((list(natives[i]), mean))
        alive = ledger.promote(rung, rung_results)
        if not alive:
            break
    return history


def main(argv=None) -> None:
    """Build trunks once, run the strategy loop, report the best config."""
    args = parse_args(argv)
    space, kinds = build_parameter_space(args.params.split(","))
    controls = Controls(
        step_years=args.step_myr * 1_000_000.0,
        node_density=args.node_density,
        trunk_years=args.trunk_myr * 1_000_000.0,
        horizon_years=args.horizon_myr * 1_000_000.0,
    )
    out_dir = args.out.parent
    trunks = load_trunks(args, controls, out_dir)
    seeds = sorted(trunks)
    if args.check_divergence:
        gaps = check_divergence(seeds[0], kinds, controls, {p.name: 1.0 for p in space.params}, out_dir)
        print(json.dumps({"divergence": gaps}, indent=1, sort_keys=True))
    cache = EvaluationCache(str(out_dir / "opt_cache.jsonl"))
    if args.strategy == "random":
        history = optimize_random(space, kinds, trunks, seeds, controls, args, cache)
    elif args.strategy == "halving":
        history = optimize_halving(space, kinds, trunks, seeds, controls, args, cache)
    else:
        history = optimize_gp(space, kinds, trunks, seeds, controls, args, cache)
    scored = [(dict(zip([p.name for p in space.params], row)), mean) for row, mean in history if mean is not None]
    if scored:
        best_values, best_mean = min(scored, key=lambda item: item[1])
        print(json.dumps({"best": best_values, "mean_objective": best_mean, "evals": len(history)}, indent=1))
    else:
        print(json.dumps({"best": None, "evals": len(history)}))


if __name__ == "__main__":
    main()
