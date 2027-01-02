"""Profile the real combined animation route locally on macOS. From the worktree root:
frontend/node_modules/.bin/esbuild bin/debug/profile_combined.ts --bundle --minify --define:import.meta.env='{"PROD":true}' --outfile=frontend/node_modules/.profile-combined.js
PYTHONPATH=backend backend/.venv/bin/python bin/debug/profile_combined.py SAVE OUTPUT FRAMES STEPS_PER_FRAME PROFILE_STEPS
Use comma-separated one-based step numbers or 0 to disable cProfile. Check compute budget first.
For exact comparisons use PROFILE_EXACT=1 PYTHONHASHSEED=0, an absolute
PYTHONPATH to the tested backend, and no cProfile. See analysis/exploration-lake-mapping-cache.
The app import must precede profile_phases, which adds the profiler checkout to sys.path.
"""

import base64
import cProfile
import hashlib
import json
import os
import resource
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
import uvicorn
from fastapi.responses import HTMLResponse, FileResponse
from app import main, mp4_encoder, persistence, render_image, trace, client_frames
import profile_phases

save, dest, frames, steps, sampled = sys.argv[1:]
exact = bool(os.getenv("PROFILE_EXACT"))
if exact:
    import animation_exact
    assert os.environ.get("PYTHONHASHSEED") == "0"
    assert Path(main.__file__).resolve().parents[1] == Path(os.environ["PYTHONPATH"]).resolve()
    mapping = animation_exact.install()
out = Path(dest)
out.mkdir(parents=True, exist_ok=False)
clock = time.perf_counter
origin = clock()


def log(kind, **data):
    row = dict(t=clock() - origin, kind=kind, **data)
    with (out / "trace.jsonl").open("a") as f:
        print(json.dumps(row), file=f)
    print(
        kind, {k: v for k, v in data.items() if k not in ("spans", "video")}, flush=True
    )


session = main._wire_session(main._registry.create())
raw = Path(save).read_bytes()
world = session.world = persistence.load_world_bytes(raw)
world.lake_step_years = 50
log(
    "config",
    sha256=hashlib.sha256(raw).hexdigest(),
    seed=world.seed,
    years=world.elapsed_years,
    nodes=sum(p.node_count() for p in world.plates),
    plates=len(world.plates),
    frames=int(frames),
    steps=int(steps),
    missing=profile_phases.install(),
    controls={
        key: getattr(world, key, None)
        for key in (
            "lake_step_years",
            "lake_stop_mode",
            "glacier_step_years",
            "glacier_stop_mode",
            "simulate_glacier_march",
            "wind_model",
            "node_density",
            "climate_density",
            "fluid_density",
            "ocean_nside",
            "groundwater_share",
        )
    },
)
del raw
n = 0

orig = mp4_encoder._run_cancellable_step


def measure_step(w, step_fn, years, stop):
    global n
    n += 1
    if exact:
        mapping.update(builds=0, build_s=0.0)
    prof = cProfile.Profile() if str(n) in sampled.split(",") else None
    begun = ended = spans = None

    def measured(work, years):
        nonlocal begun, ended, spans
        begun = clock()
        step_fn(work, years)
        ended = clock()
        spans = {" > ".join(k): v for k, v in rec.snapshot().items()}

    if prof:
        prof.enable()
    t = clock()
    assert stop is not None
    ok = orig(w, measured, years, stop)
    finish = clock()
    if prof:
        prof.disable()
        prof.dump_stats(str(out / f"step{n}.pstats"))
    if not ok:
        return False
    if exact:
        log("state", n=n, **mapping, **animation_exact.fingerprint(w))
    log(
        "step",
        n=n,
        profile=bool(prof),
        years=w.elapsed_years,
        stage=begun - t,
        body=ended - begun,
        wall=finish - t,
        spans=spans,
        rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
    )
    return ok


rec = None
old_record = trace.recording


def capture(r=None):
    global rec
    rec = r
    return old_record(r)


trace.recording = capture
mp4_encoder._run_cancellable_step = measure_step


def time_call(cls, name):
    old = getattr(cls, name)

    def timed(*args, **kwargs):
        t = clock()
        value = old(*args, **kwargs)
        log(name, s=clock() - t, n=n)
        return value

    setattr(cls, name, timed)


for obj, names in [
    (
        main,
        [
            "_client_frame_snapshot",
            "_record_frame_checkpoint_locked",
            "_globe_payload",
            "_line_layers_payload",
        ],
    ),
    (
        main.globe_mesh,
        [
            "globe_mesh",
            "field_attributes",
            "encode",
            "fill_from_nearest",
            "_biome_grids",
        ],
    ),
    (render_image, ["_classify_biome_grid"]),
    (mp4_encoder.Mp4FrameEncoder, ["add_rgb", "flush", "close"]),
    (client_frames.ClientFrameExchange, ["submit", "wait"]),
]:
    for name in names:
        time_call(obj, name)

finished = threading.Event()
app = main.app


@app.get("/profile")
def page():
    return HTMLResponse('<script defer src="/profile.js"></script>')


@app.get("/profile.js")
def script():
    return FileResponse(
        "frontend/node_modules/.profile-combined.js", media_type="text/javascript"
    )


@app.get("/params")
def params():
    return {"id": session.world_id, "frames": int(frames), "steps": int(steps)}


@app.post("/timings")
def timings(payload: dict):
    if video := payload.pop("video", None):
        (out / "combined.mp4").write_bytes(base64.b64decode(video))
    log("client", **payload, rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    finished.set()
    return {}


with socket.socket() as sock, tempfile.TemporaryDirectory() as tmp:
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="warning"))
    worker = threading.Thread(
        target=server.run, kwargs={"sockets": [sock]}, daemon=True
    )
    worker.start()
    while not server.started:
        if server.should_exit or not worker.is_alive():
            raise RuntimeError("The local animation server failed to start")
        time.sleep(0.05)
    with (out / "chrome.log").open("w") as err:
        proc = subprocess.Popen(
            [
                "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                "--headless",
                "--no-first-run",
                "--disable-background-networking",
                "--disable-default-apps",
                "--user-data-dir=" + tmp,
                f"http://127.0.0.1:{port}/profile",
            ],
            stderr=err,
        )
        try:
            if not finished.wait(1200):
                raise TimeoutError("browser did not finish")
        finally:
            proc.terminate()
            proc.wait(timeout=10)
            server.should_exit = True
            worker.join(3)
