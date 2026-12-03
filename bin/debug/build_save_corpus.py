#!/usr/bin/env python3
"""Build a stratified ~40-world evaluation save corpus with intra-world checkpointing (#1142).

Deterministically plans 40 worlds (24 × 1x + 16 × 4x; 6 at t=0, 26 young at 30 Myr, 8 mature
at 200 Myr), split into disjoint `eval20` (with a 4-world `smoke` subset) and `heldout`
cohorts. Saves `.bloom` files under `$MANTLE_BLOOM_SAVES_DIR/corpus/<corpus-id>/` and writes a
compact metadata manifest under `analysis/eval-corpus/<corpus-id>.json`.

Usage:
    backend/.venv/bin/python bin/debug/build_save_corpus.py --dry-run
    backend/.venv/bin/python bin/debug/build_save_corpus.py --corpus-id v1 --cohort smoke
    backend/.venv/bin/python bin/debug/build_save_corpus.py --corpus-id v1
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
DEFAULT_CORPUS_ID = "v1"
DEFAULT_STEP_YEARS = 1_000_000.0
DEFAULT_CHECKPOINT_MYR = 25.0
DEFAULT_SAVES_DIR = Path.home() / "Documents" / "Mantle-Bloom Saves"
DEFAULT_MANIFEST_DIR = REPO_ROOT / "analysis" / "eval-corpus"

# Rough wall-clock estimates (minutes per world) for --dry-run planning only.
EST_MINUTES = {
    ("t0", 1): 0.1,
    ("t0", 4): 0.4,
    ("young", 1): 4.0,
    ("young", 4): 18.0,
    ("mature", 1): 25.0,
    ("mature", 4): 120.0,
}

# Exact 40-world stratification: (cohort, age_bucket, target_myr, node_density, count)
STRATIFICATION_SLOTS: tuple[tuple[str, str, float, int, int], ...] = (
    ("eval20", "t0", 0.0, 1, 2),
    ("eval20", "t0", 0.0, 4, 1),
    ("eval20", "young", 30.0, 1, 8),
    ("eval20", "young", 30.0, 4, 5),
    ("eval20", "mature", 200.0, 1, 3),
    ("eval20", "mature", 200.0, 4, 1),
    ("heldout", "t0", 0.0, 1, 2),
    ("heldout", "t0", 0.0, 4, 1),
    ("heldout", "young", 30.0, 1, 7),
    ("heldout", "young", 30.0, 4, 6),
    ("heldout", "mature", 200.0, 1, 2),
    ("heldout", "mature", 200.0, 4, 2),
)


def seed_for_label(label: str) -> int:
    return int.from_bytes(hashlib.sha256(label.encode("utf-8")).digest()[:4], "big") & 0x7FFFFFFF


def _collect_ints(value: Any) -> set[int]:
    if isinstance(value, dict):
        return set().union(*(_collect_ints(v) for v in value.values())) if value else set()
    if isinstance(value, list):
        return {int(v) for v in value if isinstance(v, int)}
    return set()


def load_excluded_seeds(repo_root: Path = REPO_ROOT) -> set[int]:
    excluded: set[int] = set()
    for rel in (
        "analysis/issue797/g2-seed-preregistration.json",
        "analysis/issue958/development-seeds.json",
    ):
        path = repo_root / rel
        if path.is_file():
            try:
                excluded |= _collect_ints(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
    return excluded


def _next_unique_seed(corpus_id: str, cohort: str, used: set[int], index: int) -> tuple[int, int]:
    while True:
        label = f"mantle-bloom/corpus/{corpus_id}/{cohort}/{index:02d}"
        index += 1
        seed = seed_for_label(label)
        if seed != 0 and seed not in used:
            used.add(seed)
            return seed, index


def save_filename(seed: int, target_myr: float, node_density: int) -> str:
    years = int(round(target_myr * 1_000_000))
    return f"mantle-bloom-seed{seed}-{years}y-d{int(node_density)}.bloom"


def _tag_smoke_worlds(entries: list[dict[str, Any]]) -> None:
    targets = (("t0", 1), ("young", 1), ("young", 4), ("mature", 1))
    for age_bucket, density in targets:
        match = next(
            (
                e
                for e in entries
                if "eval20" in e["cohorts"]
                and e["age_bucket"] == age_bucket
                and e["node_density"] == density
                and "smoke" not in e["cohorts"]
            ),
            None,
        )
        if match is not None:
            match["cohorts"].append("smoke")


def build_corpus_plan(
    corpus_id: str = DEFAULT_CORPUS_ID,
    *,
    exclude_seeds: set[int] | None = None,
    step_years: float = DEFAULT_STEP_YEARS,
) -> list[dict[str, Any]]:
    """Return the deterministic 40-world stratified corpus plan."""
    used = set(exclude_seeds) if exclude_seeds is not None else load_excluded_seeds()
    indices = {"eval20": 0, "heldout": 0}
    young_by_cohort_density: dict[tuple[str, int], list[dict[str, Any]]] = {}
    entries: list[dict[str, Any]] = []

    for cohort, age_bucket, target_myr, density, count in STRATIFICATION_SLOTS:
        for _ in range(count):
            parent_filename = ""
            if age_bucket == "mature":
                pool = young_by_cohort_density[(cohort, density)]
                parent = pool.pop(0)
                seed = int(parent["seed"])
                parent_filename = str(parent["filename"])
            else:
                seed, indices[cohort] = _next_unique_seed(corpus_id, cohort, used, indices[cohort])
            entry: dict[str, Any] = {
                "filename": save_filename(seed, target_myr, density),
                "seed": seed,
                "node_density": density,
                "target_myr": target_myr,
                "step_years": step_years,
                "age_bucket": age_bucket,
                "cohorts": [cohort],
                "parent_young_filename": parent_filename,
                "bucket_name": "",
                "sha1": "",
                "sha256": "",
            }
            entries.append(entry)
            if age_bucket == "young":
                young_by_cohort_density.setdefault((cohort, density), []).append(entry)

    _tag_smoke_worlds(entries)
    return entries


def resolve_saves_dir(environ: dict[str, str] | None = None) -> Path:
    env = os.environ if environ is None else environ
    raw = env.get("MANTLE_BLOOM_SAVES_DIR", "").strip()
    if raw:
        return Path(os.path.expandvars(raw)).expanduser()
    return DEFAULT_SAVES_DIR


def _file_hashes(path: Path) -> tuple[str, str]:
    h1, h256 = hashlib.sha1(), hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1 << 20):
            h1.update(chunk)
            h256.update(chunk)
    return h1.hexdigest(), h256.hexdigest()


def _write_bytes_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".part")
    try:
        partial.write_bytes(data)
        os.replace(partial, path)
    finally:
        partial.unlink(missing_ok=True)


def _check_compute_budget(
    age_bucket: str,
    node_density: int,
    *,
    poll_seconds: float = 60.0,
    max_wait_seconds: float = 3600.0,
) -> None:
    gb = 7 if (age_bucket == "mature" or node_density >= 4) else 3
    cmd = [
        sys.executable,
        str(REPO_ROOT / "bin" / "compute_budget.py"),
        "check",
        "--run",
        "sim",
        "--gb",
        str(gb),
        "--exclude-pid",
        str(os.getpid()),
    ]
    deadline = time.monotonic() + max_wait_seconds
    while True:
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode == 0:
            return
        detail = (proc.stdout or proc.stderr).strip()
        if proc.returncode == 3 and "WAIT:" in detail and time.monotonic() < deadline:
            print(f"waiting for compute budget ({detail}); sleeping {poll_seconds:.0f}s...", file=sys.stderr)
            time.sleep(poll_seconds)
            continue
        raise RuntimeError(f"compute_budget refused run (exit {proc.returncode}: {detail})")


def _import_backend():
    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))
    from app import persistence, world as world_mod  # noqa: E402

    return persistence, world_mod


def _load_starting_world(
    entry: dict[str, Any],
    corpus_dir: Path,
    ckpt_path: Path,
    persistence,
    world_mod,
):
    if ckpt_path.is_file():
        return persistence.load_world_bytes(ckpt_path.read_bytes())
    parent_name = entry.get("parent_young_filename", "")
    if parent_name:
        parent_path = corpus_dir / parent_name
        if parent_path.is_file():
            return persistence.load_world_bytes(parent_path.read_bytes())
    return world_mod.generate_world(
        seed=int(entry["seed"]),
        node_density=float(entry["node_density"]),
    )


def build_one_world(
    entry: dict[str, Any],
    corpus_dir: Path,
    *,
    checkpoint_myr: float = DEFAULT_CHECKPOINT_MYR,
    overwrite: bool = False,
    persistence=None,
    world_mod=None,
) -> Path:
    """Generate or resume one corpus save with periodic `.ckpt.bloom` checkpoints."""
    dest = corpus_dir / entry["filename"]
    expected_sha256 = entry.get("sha256", "")
    if dest.is_file():
        sha1, sha256 = _file_hashes(dest)
        if not expected_sha256 or sha256 == expected_sha256:
            entry["sha1"], entry["sha256"] = sha1, sha256
            return dest
        if not overwrite:
            raise ValueError(
                f"{dest} SHA-256 ({sha256[:12]}) mismatches manifest ({expected_sha256[:12]}); "
                "pass --overwrite to rebuild"
            )

    if persistence is None or world_mod is None:
        persistence, world_mod = _import_backend()

    ckpt_path = corpus_dir / f"{entry['filename']}.ckpt.bloom"
    world = _load_starting_world(entry, corpus_dir, ckpt_path, persistence, world_mod)
    target_years = float(entry["target_myr"]) * 1_000_000.0
    step_years = float(entry["step_years"])
    ckpt_years = checkpoint_myr * 1_000_000.0
    last_ckpt_years = float(world.elapsed_years)

    while float(world.elapsed_years) + 1.0 < target_years:
        remaining = target_years - float(world.elapsed_years)
        dt = min(step_years, remaining)
        world_mod.step_world(world, dt)
        if ckpt_years > 0 and (float(world.elapsed_years) - last_ckpt_years) >= ckpt_years:
            _write_bytes_atomic(ckpt_path, persistence.save_world_bytes(world))
            last_ckpt_years = float(world.elapsed_years)

    _write_bytes_atomic(dest, persistence.save_world_bytes(world))
    ckpt_path.unlink(missing_ok=True)
    entry["sha1"], entry["sha256"] = _file_hashes(dest)
    return dest


def _git_head() -> str:
    proc = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, capture_output=True, text=True, check=False
    )
    return proc.stdout.strip() if proc.returncode == 0 else ""


def estimate_minutes(entries: list[dict[str, Any]]) -> dict[str, float]:
    by_bucket: dict[str, float] = {}
    for entry in entries:
        key = (str(entry["age_bucket"]), int(entry["node_density"]))
        mins = EST_MINUTES.get(key, 10.0)
        label = f"{entry['age_bucket']} d{entry['node_density']}"
        by_bucket[label] = by_bucket.get(label, 0.0) + mins
    by_bucket["total"] = sum(by_bucket.values())
    return by_bucket


def write_manifest(
    manifest_path: Path,
    corpus_id: str,
    entries: list[dict[str, Any]],
    *,
    commit: str = "",
) -> dict[str, Any]:
    payload = {
        "corpus_id": corpus_id,
        "commit": commit or _git_head(),
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "generation_options": {
            "step_years": entries[0]["step_years"] if entries else DEFAULT_STEP_YEARS,
        },
        "worlds": entries,
    }
    _write_bytes_atomic(manifest_path, (json.dumps(payload, indent=2) + "\n").encode("utf-8"))
    return payload


def _filter_entries(entries: list[dict[str, Any]], cohort: str) -> list[dict[str, Any]]:
    if cohort == "all":
        return entries
    return [e for e in entries if cohort in e["cohorts"]]


def _merge_existing_manifest(entries: list[dict[str, Any]], manifest_path: Path) -> None:
    if not manifest_path.is_file():
        return
    try:
        existing = json.loads(manifest_path.read_text(encoding="utf-8")).get("worlds", [])
    except (OSError, ValueError):
        return
    by_name = {w["filename"]: w for w in existing if "filename" in w}
    for entry in entries:
        prior = by_name.get(entry["filename"])
        if prior:
            entry["sha1"] = prior.get("sha1", entry["sha1"])
            entry["sha256"] = prior.get("sha256", entry["sha256"])
            entry["bucket_name"] = prior.get("bucket_name", entry["bucket_name"])


def print_dry_run_summary(corpus_id: str, entries: list[dict[str, Any]], corpus_dir: Path) -> None:
    est = estimate_minutes(entries)
    print(f"Corpus plan '{corpus_id}': {len(entries)} world(s) -> {corpus_dir}")
    for cohort in ("smoke", "eval20", "heldout"):
        subset = [e for e in entries if cohort in e["cohorts"]]
        d1 = sum(1 for e in subset if e["node_density"] == 1)
        d4 = sum(1 for e in subset if e["node_density"] == 4)
        print(f"  cohort {cohort:8s}: {len(subset):2d} worlds (1x={d1}, 4x={d4})")
    print("Estimated wall-clock time (approx):")
    for label, mins in est.items():
        if label != "total":
            print(f"  {label:12s}: {mins:6.1f} min")
    print(f"  {'total':12s}: {est['total'] / 60.0:6.1f} hr ({est['total']:.0f} min)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--corpus-id", default=DEFAULT_CORPUS_ID, help="Corpus version ID (default: v1)")
    parser.add_argument(
        "--cohort",
        choices=("all", "smoke", "eval20", "heldout"),
        default="all",
        help="Filter which cohort to build (default: all)",
    )
    parser.add_argument("--step-years", type=float, default=DEFAULT_STEP_YEARS)
    parser.add_argument("--checkpoint-myr", type=float, default=DEFAULT_CHECKPOINT_MYR)
    parser.add_argument("--manifest-dir", type=Path, default=DEFAULT_MANIFEST_DIR)
    parser.add_argument("--saves-dir", type=Path, default=None)
    parser.add_argument("--no-budget-check", action="store_true")
    parser.add_argument("--overwrite", action="store_true", help="Rebuild saves whose hash mismatches manifest")
    parser.add_argument("--dry-run", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    saves_dir = args.saves_dir or resolve_saves_dir()
    corpus_dir = saves_dir / "corpus" / args.corpus_id
    manifest_path = args.manifest_dir / f"{args.corpus_id}.json"

    plan = build_corpus_plan(args.corpus_id, step_years=args.step_years)
    _merge_existing_manifest(plan, manifest_path)
    selected = _filter_entries(plan, args.cohort)

    if args.dry_run:
        print_dry_run_summary(args.corpus_id, selected, corpus_dir)
        return 0

    persistence, world_mod = _import_backend()
    # Build t0 and young worlds before mature so mature worlds reuse their cohort's young saves.
    order = {"t0": 0, "young": 1, "mature": 2}
    ordered = sorted(selected, key=lambda e: (order[e["age_bucket"]], e["node_density"], e["filename"]))
    for idx, entry in enumerate(ordered, start=1):
        if not args.no_budget_check:
            _check_compute_budget(entry["age_bucket"], int(entry["node_density"]))
        t0 = time.perf_counter()
        out_path = build_one_world(
            entry,
            corpus_dir,
            checkpoint_myr=args.checkpoint_myr,
            overwrite=args.overwrite,
            persistence=persistence,
            world_mod=world_mod,
        )
        write_manifest(manifest_path, args.corpus_id, plan)
        print(f"[{idx}/{len(ordered)}] {out_path.name} ({time.perf_counter() - t0:.1f}s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
