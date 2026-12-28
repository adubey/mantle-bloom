"""Collect comparable exact-save fingerprints outside each timed animation step.

Run profile_combined.py with PROFILE_EXACT=1 PYTHONHASHSEED=0 and PYTHONPATH
pointing at the backend worktree under test. Keep the same profiler checkout
and renderer bundle for both arms.
"""

import hashlib
import io
import json
import zipfile
from time import perf_counter

from app import persistence
from app.hydroclimate import lakes


def install():
    """Count full mapping builds without inspecting individual bodies."""
    original = lakes._body_leaf_mapping
    stats = dict(builds=0, build_s=0.0)

    def timed(*args, **kwargs):
        start = perf_counter()
        result = original(*args, **kwargs)
        stats["build_s"] += perf_counter() - start
        stats["builds"] += 1
        return result

    lakes._body_leaf_mapping = timed
    return stats


def fingerprint(world):
    # Include every zipped array (packed dataclass columns and stats too).
    # Ignore ZIP entry dates, and remove just the known timer in the JSON copy.
    started = perf_counter()
    with zipfile.ZipFile(io.BytesIO(persistence.save_exact_bytes(world))) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        pairs = manifest["world"]["collision_polarity_stats"]["__dict__"]
        timers = [pair for pair in pairs if pair[0] == "prepass_seconds"]
        assert len(timers) == 1
        timers[0][1] = 0.0
        scalar_bytes = json.dumps(manifest, sort_keys=True).encode()
        payloads = {}
        for name in sorted(archive.namelist()):
            if name != "manifest.json":
                payloads[name] = hashlib.sha256(archive.read(name)).hexdigest()
        assert len(payloads) == len(archive.namelist()) - 1
        return dict(
            manifest=hashlib.sha256(scalar_bytes).hexdigest(),
            arrays=hashlib.sha256(json.dumps(payloads).encode()).hexdigest(),
            count=len(payloads),
            verification_s=perf_counter() - started,
        )
