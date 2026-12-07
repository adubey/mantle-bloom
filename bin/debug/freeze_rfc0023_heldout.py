"""Freeze RFC 0023's 20 held-out seeds, before any G2 run (#1173).

Usage (repo root):
    python3 bin/debug/freeze_rfc0023_heldout.py [--check]

Derives 20 seeds from ``mantle-bloom/rfc0023/v1/heldout/{index:02d}`` via `freeze_rfc0021_heldout.seed_for` (SHA-256 of
the UTF-8 label, first four bytes big-endian uint32 masked with ``0x7fffffff``), skipping zero, repeats, every seed in
``analysis/issue797/g2-seed-preregistration.json``, ``analysis/issue958/development-seeds.json`` and
``analysis/issue958/heldout-seeds.json``. Also names the 50 Myr full-stepping acceptance seed at index
``SHA-256("mantle-bloom/rfc0023/v1/fullstep")[:4] mod 20``. Writes ``analysis/rfc0023/heldout-seeds.json`` or verifies
it under ``--check``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import freeze_rfc0021_heldout as base  # noqa: E402

REPO = base.REPO
OUT = REPO / "analysis/rfc0023/heldout-seeds.json"
TEMPLATE = "mantle-bloom/rfc0023/v1/heldout/{index:02d}"
FULLSTEP_LABEL = "mantle-bloom/rfc0023/v1/fullstep"
COUNT = 20

_ids = base._ids


def _exclusion_tables() -> list[tuple[str, set[int]]]:
    prereg = json.loads((REPO / "analysis/issue797/g2-seed-preregistration.json").read_text())
    rfc18 = _ids(prereg["excluded_sets"]) | _ids(prereg["heldout_seeds"]) | _ids(prereg["reserve_seeds"])
    dev = {int(v) for v in json.loads((REPO / "analysis/issue958/development-seeds.json").read_text())["seeds"]}
    rfc21 = {int(v) for v in json.loads((REPO / "analysis/issue958/heldout-seeds.json").read_text())["heldout_seeds"]}
    return [("rfc0018_preregistration", rfc18), ("development", dev), ("rfc0021_heldout", rfc21)]


def derive() -> dict:
    tables = _exclusion_tables()
    chosen: list[int] = []
    chosen_labels: list[str] = []
    rejected: list[dict] = []
    idx = 0
    while len(chosen) < COUNT:
        tag = TEMPLATE.format(index=idx)
        idx += 1
        candidate = base.seed_for(tag)
        hit = "zero" if candidate == 0 else ("repeat" if candidate in chosen else None)
        if hit is None:
            hit = next((name for name, pool in tables if candidate in pool), None)
        if hit is not None:
            rejected.append({"label": tag, "seed": candidate, "reason": hit})
            continue
        chosen.append(candidate)
        chosen_labels.append(tag)

    chosen_set = set(chosen)
    for name, pool in tables:
        assert not (chosen_set & pool), f"held-out set overlaps {name}"
    assert len(chosen_set) == COUNT
    fs_idx = int.from_bytes(hashlib.sha256(FULLSTEP_LABEL.encode("utf-8")).digest()[:4], "big") % COUNT
    return {
        "protocol": "RFC0023-heldout-v1",
        "status": "frozen_before_any_G2_run",
        "derivation": (
            "SHA-256(UTF-8 label), first 4 bytes big-endian uint32 masked with 0x7fffffff; skip zero, repeats, "
            "every seed in analysis/issue797/g2-seed-preregistration.json, the development seeds and RFC 0021's "
            "held-out seeds"
        ),
        "label_template": TEMPLATE,
        "heldout_seeds": chosen,
        "heldout_labels": chosen_labels,
        "skipped": rejected,
        "fullstep_label": FULLSTEP_LABEL,
        "fullstep_index": fs_idx,
        "fullstep_seed": chosen[fs_idx],
        "development_overlap_count": 0,
        "rfc0018_overlap_count": 0,
        "rfc0021_overlap_count": 0,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true")
    check_only = ap.parse_args().check
    expected = derive()
    if check_only:
        on_disk = json.loads(OUT.read_text())
        if (on_disk["heldout_seeds"], on_disk["fullstep_seed"]) != (expected["heldout_seeds"], expected["fullstep_seed"]):
            sys.exit("the frozen held-out set does not match its derivation")
        print("held-out set matches its derivation")
        return
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(expected, indent=1) + "\n")
    print(json.dumps(expected["heldout_seeds"]))


if __name__ == "__main__":
    main()
