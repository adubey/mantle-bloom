"""Compare exact animation captures and summarize each recording.

    backend/.venv/bin/python bin/debug/compare_animation_exact.py BASE CANDIDATE [MORE ...]

Provide all control and candidate capture directories for one input. Validation
fails on any mismatched step state, frame, save checksum or controls.
"""

import hashlib
import json
from pathlib import Path
import sys

import av


def summarize(directory):
    records = [
        json.loads(row) for row in (directory / "trace.jsonl").read_text().splitlines()
    ]

    def events(kind):
        return [r for r in records if r["kind"] == kind]

    (config,) = events("config")
    (client,) = events("client")
    steps, states = events("step"), events("state")
    count = config["frames"]
    assert not client.get("error") and not client["stopped"] and not config["missing"]
    assert len(steps) == len(states) == (count - 1) * config["steps"]
    assert len(client["timings"]) == len(events("add_rgb")) == count
    for i, (step, state) in enumerate(zip(steps, states), 1):
        assert step["n"] == state["n"] == i and not step["profile"]
        assert step["years"] == config["years"] + 10_000 * i
    pixels = []
    with av.open(str(directory / "combined.mp4")) as video:
        for frame in video.decode(video=0):
            image = frame.to_ndarray(format="rgb24")
            assert image.shape == (1222, 2200, 3)
            pixels.append(hashlib.sha256(image.tobytes()).hexdigest())
    assert len(pixels) == len(set(pixels)) == count
    verification = sum(s["verification_s"] for s in states)
    durations = [s["wall"] for s in steps]
    timings = dict(
        steps_s=sum(durations),
        per_step_s=durations,
        lake_s=sum(
            span[1]
            for step in steps
            for key, span in step["spans"].items()
            if key.endswith("Resolving lakes")
        ),
        recording_s=client["total"],
        verification_s=verification,
        recording_minus_verification_s=client["total"] - verification,
        mapping_builds=sum(s["builds"] for s in states),
        mapping_build_s=sum(s["build_s"] for s in states),
        peak_backend_gib=client["rss"] / 2**30,
    )
    fingerprints = dict(
        config={k: v for k, v in config.items() if k != "t"},
        checkpoints=[
            {k: s[k] for k in ("manifest", "arrays", "count")} for s in states
        ],
        rgb_frames=pixels,
    )
    return timings, fingerprints


def main():
    if len(sys.argv) < 3:
        raise SystemExit("Provide at least two capture directories for the same world")
    if not __debug__:
        raise SystemExit("Validation requires Python assertions to be enabled")
    reference = None
    runs = {}
    for arg in sys.argv[1:]:
        path = Path(arg)
        if path.name in runs:
            raise SystemExit(f"Duplicate capture label: {path.name}")
        timing, fingerprint = summarize(path)
        if reference is None:
            reference = fingerprint
        for key, value in reference.items():
            if fingerprint[key] != value:
                raise ValueError(
                    f"{path.name} differs in {key}: {fingerprint[key]} vs {value}"
                )
        runs[path.name] = timing
    print(json.dumps(dict(shared=reference, runs=runs), indent=2))


if __name__ == "__main__":
    main()
