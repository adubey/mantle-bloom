"""Unit tests for bin/debug/build_save_corpus.py (#1142)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
B2_SCRIPT = REPO_ROOT / "bin" / "b2_saves.py"
CORPUS_SCRIPT = REPO_ROOT / "bin" / "debug" / "build_save_corpus.py"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


b2 = _load("b2_saves_for_corpus", B2_SCRIPT)
corpus = _load("build_save_corpus", CORPUS_SCRIPT)


def test_corpus_plan_stratification_disjoint_cohorts_and_naming():
    plan = corpus.build_corpus_plan("v1", exclude_seeds={999})
    assert len(plan) == 40
    assert sum(1 for e in plan if e["node_density"] == 1) == 24
    assert sum(1 for e in plan if e["node_density"] == 4) == 16
    assert sum(1 for e in plan if e["age_bucket"] == "t0") == 6
    assert sum(1 for e in plan if e["age_bucket"] == "young") == 26
    assert sum(1 for e in plan if e["age_bucket"] == "mature") == 8

    eval20 = [e for e in plan if "eval20" in e["cohorts"]]
    heldout = [e for e in plan if "heldout" in e["cohorts"]]
    smoke = [e for e in plan if "smoke" in e["cohorts"]]
    assert len(eval20) == 20
    assert len(heldout) == 20
    assert len(smoke) == 4
    assert all("eval20" in e["cohorts"] for e in smoke)

    eval_seeds = {e["seed"] for e in eval20}
    held_seeds = {e["seed"] for e in heldout}
    assert eval_seeds.isdisjoint(held_seeds)
    assert 999 not in eval_seeds | held_seeds

    # Mature worlds share a seed with a young world in the SAME cohort and density
    by_name = {e["filename"]: e for e in plan}
    for entry in plan:
        assert any(
            b2.fnmatch.fnmatchcase(entry["filename"], pat) for pat in b2.SAVE_PATTERNS
        )
        assert b2.SEED_YEARS.search(entry["filename"])
        if entry["age_bucket"] == "mature":
            parent = by_name[entry["parent_young_filename"]]
            assert parent["seed"] == entry["seed"]
            assert parent["node_density"] == entry["node_density"]
            assert set(parent["cohorts"]) & set(entry["cohorts"])


def test_build_one_world_resumes_checkpoints_and_reuses_young_save(tmp_path):
    calls: list[str] = []

    class FakePersistence:
        @staticmethod
        def save_world_bytes(world) -> bytes:
            return json.dumps(
                {"seed": world.seed, "d": world.d, "elapsed": world.elapsed_years}
            ).encode()

        @staticmethod
        def load_world_bytes(data: bytes):
            payload = json.loads(data.decode())
            return SimpleNamespace(
                seed=payload["seed"], d=payload["d"], elapsed_years=payload["elapsed"]
            )

    class FakeWorldMod:
        @staticmethod
        def generate_world(*, seed: int, node_density: float):
            calls.append(f"gen:{seed}:{int(node_density)}")
            return SimpleNamespace(seed=seed, d=node_density, elapsed_years=0.0)

        @staticmethod
        def step_world(world, dt: float) -> None:
            calls.append(f"step:{world.seed}:{int(dt)}")
            world.elapsed_years += dt

    corpus_dir = tmp_path / "corpus" / "v1"
    young_entry = {
        "filename": "mantle-bloom-seed7-30000000y-d1.bloom",
        "seed": 7,
        "node_density": 1,
        "target_myr": 30.0,
        "step_years": 10_000_000.0,
        "age_bucket": "young",
        "cohorts": ["eval20"],
        "parent_young_filename": "",
        "bucket_name": "",
        "sha1": "",
        "sha256": "",
    }
    # Pre-seed an intra-world checkpoint at 20 Myr -> young world should need only 1 step
    ckpt = corpus_dir / f"{young_entry['filename']}.ckpt.bloom"
    ckpt.parent.mkdir(parents=True, exist_ok=True)
    ckpt.write_bytes(FakePersistence.save_world_bytes(SimpleNamespace(seed=7, d=1, elapsed_years=20_000_000.0)))

    young_path = corpus.build_one_world(
        young_entry,
        corpus_dir,
        checkpoint_myr=10.0,
        persistence=FakePersistence,
        world_mod=FakeWorldMod,
    )
    assert young_path.is_file()
    assert not ckpt.exists()
    assert young_entry["sha1"] and young_entry["sha256"]
    assert calls == ["step:7:10000000"]

    # Mature world reuses the young save instead of regenerating from t=0
    calls.clear()
    mature_entry = {
        "filename": "mantle-bloom-seed7-50000000y-d1.bloom",
        "seed": 7,
        "node_density": 1,
        "target_myr": 50.0,
        "step_years": 10_000_000.0,
        "age_bucket": "mature",
        "cohorts": ["eval20"],
        "parent_young_filename": young_entry["filename"],
        "bucket_name": "",
        "sha1": "",
        "sha256": "",
    }
    mature_path = corpus.build_one_world(
        mature_entry,
        corpus_dir,
        checkpoint_myr=50.0,
        persistence=FakePersistence,
        world_mod=FakeWorldMod,
    )
    assert mature_path.is_file()
    assert calls == ["step:7:10000000", "step:7:10000000"]

    # Re-running skips existing matching file without stepping
    calls.clear()
    corpus.build_one_world(
        mature_entry, corpus_dir, persistence=FakePersistence, world_mod=FakeWorldMod
    )
    assert calls == []


def test_dry_run_cli_prints_plan_and_estimates(tmp_path, capsys):
    rc = corpus.main(
        [
            "--dry-run",
            "--corpus-id",
            "v1",
            "--manifest-dir",
            str(tmp_path / "manifests"),
            "--saves-dir",
            str(tmp_path / "Mantle-Bloom Saves"),
        ]
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "40 world(s)" in out
    assert "cohort eval20  : 20 worlds" in out
    assert "cohort heldout : 20 worlds" in out
    assert "Estimated wall-clock time" in out


def test_compute_budget_wait_retries_and_hash_mismatch_requires_overwrite(tmp_path, monkeypatch):
    results = [
        type("Proc", (), {"returncode": 3, "stdout": "WAIT: busy", "stderr": ""})(),
        type("Proc", (), {"returncode": 0, "stdout": "RUN", "stderr": ""})(),
    ]
    sleeps: list[float] = []
    monkeypatch.setattr(corpus.subprocess, "run", lambda *_a, **_k: results.pop(0))
    monkeypatch.setattr(corpus.time, "sleep", lambda s: sleeps.append(s))
    corpus._check_compute_budget("young", 1, poll_seconds=5.0, max_wait_seconds=30.0)
    assert sleeps == [5.0]

    # Unexpected non-zero exit (not WAIT) fails immediately
    monkeypatch.setattr(
        corpus.subprocess,
        "run",
        lambda *_a, **_k: type("Proc", (), {"returncode": 2, "stdout": "", "stderr": "bad flag"})(),
    )
    with pytest.raises(RuntimeError, match="exit 2"):
        corpus._check_compute_budget("young", 1, poll_seconds=5.0, max_wait_seconds=30.0)

    # Mismatched SHA-256 on existing corpus file refuses without overwrite=True
    corpus_dir = tmp_path / "corpus"
    corpus_dir.mkdir()
    entry = {
        "filename": "mantle-bloom-seed9-0y-d1.bloom",
        "seed": 9,
        "node_density": 1,
        "target_myr": 0.0,
        "step_years": 1_000_000.0,
        "sha256": "f" * 64,
    }
    (corpus_dir / entry["filename"]).write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="mismatches manifest"):
        corpus.build_one_world(entry, corpus_dir, overwrite=False, persistence=object(), world_mod=object())
