"""Run the RFC 0023 scorer with climate and biomes left on (full stepping) (#1172).

Run it with the current directory at a checkout of commit 5c2e9cb5, using that checkout's backend venv:

    backend/.venv/bin/python <path>/full_stepping_check.py --settings analysis/issue1170/settings.json \\
        --setting flow4-brake0.5 --seed 106533960 --years 50 --step-myr 1 --at 25 50 \\
        --world-knobs "$KNOBS" --out run.json

KNOBS is the world knobs of analysis/rfc0023/stage3-freeze-manifest.json. Arguments are slab_scorer.py `run`
arguments. The plates-only side of each pair is the same command on bin/debug/slab_scorer.py `run`.
"""
import runpy
import sys
from pathlib import Path

sys.path[:0] = ["bin/debug", "backend"]
import slab_scorer as ss  # noqa: E402

STATE = {}
BUILD, SCORE = ss._build_world_for_scorer, ss.OfflineFrontTracker.score_episodes_and_smearing


def build_full(*args, **kwargs):
    out = BUILD(*args, **kwargs)
    out[0].simulate_climate_biomes = True
    STATE["world"] = out[0]
    return out


def score_checked(self, myr, chunks):
    world = STATE["world"]
    if not world.simulate_climate_biomes or (myr > 0 and world.erosion_cache is None):
        raise SystemExit("full stepping is not active")
    return SCORE(self, myr, chunks)


ss._build_world_for_scorer = build_full
ss.OfflineFrontTracker.score_episodes_and_smearing = score_checked
runpy.run_path(str(Path(__file__).resolve().parent / "trench_age_diagnostic.py"), run_name="__main__")
