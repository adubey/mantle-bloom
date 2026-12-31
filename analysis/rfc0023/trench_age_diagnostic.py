"""Score one run's trench age under several definitions at once (RFC 0023, #1172).

Diagnostic for analysis/rfc0023/trench-age-diagnosis-1172.md. Run it with the current directory at a checkout of
commit 5c2e9cb5 (the frozen Candidate 2 code, in PR #1278's history), using that checkout's backend venv:

    backend/.venv/bin/python <path>/trench_age_diagnostic.py --settings analysis/issue1170/settings.json \
        --setting flow4-brake0.5 --seed 106533960 --years 150 --step-myr 1 --at 50 100 150 --out run.json

For Candidate 2 add --world-knobs with the world knobs of analysis/rfc0023/stage3-freeze-manifest.json; without it
the run is the A0 control. Arguments are slab_scorer.py `run` arguments. The scorer's own metrics are unchanged; the
extra keys are prefixed `diag_`.
"""
import math
import sys

import numpy as np

sys.path.insert(0, "bin/debug")
sys.path.insert(0, "backend")
import slab_scorer as ss  # noqa: E402

# name -> (episode gap Myr, reset on the model's detach/flip callbacks)
VARIANTS = {"gap5": (5.0, True), "gap10": (10.0, True), "gap20": (20.0, True),
            "gap3_nomodel": (3.0, False), "gap10_nomodel": (10.0, False)}

Base = ss.OfflineFrontTracker
STATE = {"world": None}


class Tracker(Base):
    def __init__(self, spacing_rad, episode_gap_myr=ss.EPISODE_GAP_MYR, chunk_m=ss.CHUNK_M):
        super().__init__(spacing_rad, episode_gap_myr, chunk_m)
        self.shadows = {n: (Base(spacing_rad, gap, chunk_m), model) for n, (gap, model) in VARIANTS.items()}
        self.shadow_chunks = {}
        # Why a running episode ended, weighted by the front length that lost it.
        self.ends = {"model_detach_or_flip": 0.0, "silence_over_gap": 0.0, "track_lost": 0.0}
        self.silences = []  # Myr between consumptions on one track

    def step(self, myr, chunks, removals, max_shift_rad=0.0, model_initial_matcher=None, model_attached_side=None):
        for name, (tracker, use_model) in self.shadows.items():
            copy = [dict(c) for c in chunks]
            tracker.step(myr, copy, removals, max_shift_rad, model_initial_matcher,
                         model_attached_side if use_model else None)
            self.shadow_chunks[name] = copy
        before = {t: (tf.episode_onset_myr, tf.last_consumed_myr) for t, tf in self.live.items()}
        length = {t: float(tf.length_m) for t, tf in self.live.items()}
        out = super().step(myr, chunks, removals, max_shift_rad, model_initial_matcher, model_attached_side)
        note_crossings(STATE["world"])
        for tid, (onset, last) in before.items():
            if onset is None:
                continue
            tf = self.live.get(tid)
            if tf is None:
                self.ends["track_lost"] += length[tid]
            elif tf.episode_onset_myr != onset:
                silent = myr - last > self.episode_gap_myr + 1e-9
                self.ends["silence_over_gap" if silent else "model_detach_or_flip"] += length[tid]
        for tid in out["consuming_front_ids"]:
            last = before.get(tid, (None, None))[1]
            if last is not None:
                self.silences.append(myr - last)
        return out

    def score_episodes_and_smearing(self, myr, chunks):
        out = super().score_episodes_and_smearing(myr, chunks)
        for name, (tracker, _) in self.shadows.items():
            row = tracker.score_episodes_and_smearing(myr, self.shadow_chunks[name])
            out[f"diag_{name}_fresh_age"] = row["trench_age_fresh_median_myr"]
            out[f"diag_{name}_consuming_fronts"] = row["active_consuming_fronts"]
        out.update(model_ages(STATE["world"]))
        out.update(threshold_ages(STATE["world"]))
        total = sum(self.ends.values()) or 1.0
        out.update({f"diag_end_share_{k}": v / total for k, v in self.ends.items()})
        s = np.array(self.silences)
        if len(s):
            out["diag_silence_share_over_3myr"] = float((s > 3.0).mean())
            out["diag_silence_share_over_10myr"] = float((s > 10.0).mean())
        return out


THRESHOLDS_KM = (50, 100, 150)
CROSSED = {t: {} for t in THRESHOLDS_KM}  # (attached plate, onset) -> first time (years) C reached t


def fresh_slabs(world):
    """(key, C km, onset years, length) of each active attached slab the model started itself."""
    for f in world.contact_fronts:
        if not math.isnan(f.inactive_since_years) or f.attached_side < 0:
            continue
        side = "a" if f.attached_side == f.plate_ids[0] else "b"
        onset = getattr(f, f"onset_{side}_years")
        if math.isfinite(onset) and not getattr(f, f"initial_slab_{side}"):
            yield (f.attached_side, onset), f.side_c(f.attached_side) / 1e3, onset, f.length_m


def note_crossings(world):
    for key, c_km, _, _ in fresh_slabs(world):
        for t in THRESHOLDS_KM:
            if c_km >= t:
                CROSSED[t].setdefault(key, world.elapsed_years)


def threshold_ages(world):
    out = {}
    slabs_now = list(fresh_slabs(world))
    total = sum(w for *_, w in slabs_now) or 1.0
    med = lambda a, w: ss.weighted_median(np.array(a, float), np.array(w, float))
    for t in THRESHOLDS_KM:
        keep = [(k, o, w) for k, c, o, w in slabs_now if c >= t]
        w = [w for *_, w in keep]
        out[f"diag_c{t}_age_since_onset"] = med([(world.elapsed_years - o) / 1e6 for _, o, _ in keep], w)
        out[f"diag_c{t}_age_since_crossing"] = med([(world.elapsed_years - CROSSED[t][k]) / 1e6 for k, _, _ in keep], w)
        out[f"diag_c{t}_length_share"] = sum(w) / total
    return out


def model_ages(world):
    """Age since onset of the simulation's own attached slabs (what T_dead and T_break keep alive)."""
    ages, weights, fresh_ages, fresh_weights = [], [], [], []
    for f in world.contact_fronts:
        if not math.isnan(f.inactive_since_years) or f.attached_side < 0:
            continue
        side = "a" if f.attached_side == f.plate_ids[0] else "b"
        onset = getattr(f, f"onset_{side}_years")
        if not math.isfinite(onset):
            continue
        age = (world.elapsed_years - onset) / 1e6
        ages.append(age)
        weights.append(f.length_m)
        if not getattr(f, f"initial_slab_{side}"):
            fresh_ages.append(age)
            fresh_weights.append(f.length_m)
    med = lambda a, w: ss.weighted_median(np.array(a, float), np.array(w, float))
    return {"diag_model_attached_age": med(ages, weights), "diag_model_fresh_age": med(fresh_ages, fresh_weights),
            "diag_model_attached_fronts": len(ages)}


def capture_world(fn):
    def wrapped(*a, **k):
        out = fn(*a, **k)
        STATE["world"] = out[0]
        return out
    return wrapped


ss.OfflineFrontTracker = Tracker
ss._build_world_for_scorer = capture_world(ss._build_world_for_scorer)
sys.argv = ["slab_scorer.py", "run", *sys.argv[1:]]
ss.main()
