"""Hosted-front-process measurements for the water lesson (#1220): first-request latency after three fresh starts,
30 warm requests over the five stops, sizes, RSS growth, and worker state after successful, invalid and limited requests.
It measures both prepared planets (Earth and the made-up one) and the prepared-map route for each (milestones 9 to 11)."""
import gzip
import json
import os
import statistics
import subprocess
import tempfile
import time
import urllib.error
import urllib.request

# Run from anywhere: python3 analysis/issue1220/hosted_measurements.py (needs backend/.venv and `npm run build` in frontend/).
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PORT = 8121
BASE = f"http://127.0.0.1:{PORT}"
STOPS = [-4, -2, 0, 2, 4]
PLANETS = ["earth", "made_up"]

def get(path, headers=None):
    req = urllib.request.Request(BASE + path, headers=headers or {})
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            body = r.read(); status = r.status; enc = r.headers.get("Content-Encoding")
    except urllib.error.HTTPError as e:
        body = e.read(); status = e.code; enc = e.headers.get("Content-Encoding")
    return status, (time.perf_counter() - t0) * 1000, len(body), enc, body

def rss_kib(pid):
    return int(subprocess.check_output(["ps", "-o", "rss=", "-p", str(pid)]).split()[0])

def start(ckpt):
    env = dict(os.environ, MANTLE_BLOOM_CHECKPOINT_DIR=ckpt, MANTLE_BLOOM_FRONTEND_DIST=f"{REPO}/frontend/dist")
    p = subprocess.Popen([f"{REPO}/backend/.venv/bin/uvicorn", "app.hosted:app", "--host", "127.0.0.1", "--port", str(PORT), "--log-level", "warning"],
                         cwd=f"{REPO}/backend", env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(200):
        try:
            if get("/health")[0] == 200: return p
        except Exception:
            pass
        time.sleep(0.1)
    p.kill(); raise SystemExit("hosted app did not become ready")

def children(pid):
    out = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True).stdout.split()
    return out

def warm_requests(path, count=30):
    """`count` warm requests to one path: (sorted latencies in ms, body size in bytes, gzip size of the last body)."""
    times, size, body = [], 0, b""
    for _ in range(count):
        st, ms, size, _enc, body = get(path)
        assert st == 200, (path, st)
        times.append(ms)
    times.sort()
    return times, size, len(gzip.compress(body))

def summary(times):
    return dict(p50_ms=round(statistics.median(times), 2), p95_ms=round(times[int(0.95 * len(times)) - 1], 2), max_ms=round(times[-1], 2))

def worker_running(pid):
    # /statusz is owner-only, so a worker is looked for as what it is: a child process of the front process.
    return bool(children(pid))

report = {"machine": subprocess.check_output(["sysctl", "-n", "machdep.cpu.brand_string"], text=True).strip(), "first_ms": []}
ckpt = tempfile.mkdtemp(prefix="water-ckpt-")
for i in range(3):
    p = start(ckpt)
    try:
        rss0 = rss_kib(p.pid)
        status, ms, size, enc, _ = get("/public/lessons/water?sunlight=0")
        report["first_ms"].append(round(ms, 1)); assert status == 200, status
        # The first map of each planet is a first read of that planet's file for the map, a first parse for the other planet.
        report.setdefault("first_map_ms", []).append(round(get("/public/lessons/water/map?planet=earth")[1], 1))
        report.setdefault("first_made_up_ms", []).append(round(get("/public/lessons/water?planet=made_up&sunlight=0")[1], 1))
        report.setdefault("first_made_up_map_ms", []).append(round(get("/public/lessons/water/map?planet=made_up")[1], 1))
        if i == 2:
            for s in STOPS: assert get(f"/public/lessons/water?sunlight={s}")[0] == 200
            rss_after = rss_kib(p.pid)
            warm, sizes = [], []
            for n in range(30):
                st, ms, size, enc, body = get(f"/public/lessons/water?sunlight={STOPS[n % 5]}")
                assert st == 200; warm.append(ms); sizes.append(size)
            warm.sort()
            report.update(warm_p50_ms=round(statistics.median(warm), 2), warm_p95_ms=round(warm[int(0.95 * len(warm)) - 1], 2), warm_max_ms=round(warm[-1], 2),
                          bytes_per_setting=sizes[:5], gzip_bytes=len(gzip.compress(body)),
                          rss_before_kib=rss0, rss_after_all_stops_kib=rss_after, rss_delta_kib=rss_after - rss0)
            # both planets and the map routes, warm, then the memory the whole lot holds
            for planet in PLANETS:
                time.sleep(11)  # the lesson limiter allows 60 requests per 10 seconds: start each group in a fresh window
                for s_ in STOPS: assert get(f"/public/lessons/water?planet={planet}&sunlight={s_}")[0] == 200
                times, size, gz = warm_requests(f"/public/lessons/water/map?planet={planet}")
                report[f"map_{planet}"] = dict(bytes=size, gzip_bytes=gz, **summary(times))
                time.sleep(11)
                times, size, gz = warm_requests(f"/public/lessons/water?planet={planet}&sunlight=4")
                report[f"numbers_{planet}"] = dict(bytes=size, gzip_bytes=gz, **summary(times))
            report["rss_after_both_planets_and_maps_kib"] = rss_kib(p.pid)
            report["rss_delta_both_planets_kib"] = report["rss_after_both_planets_and_maps_kib"] - rss0
            report["unknown_planet_status"] = [get("/public/lessons/water?planet=mars")[0], get("/public/lessons/water/map?planet=mars")[0]]
            # a validation failure, a snapped value, then a burst past the limiter
            report["invalid_status"] = get("/public/lessons/water?sunlight=abc")[0]
            report["nan_status"] = get("/public/lessons/water?sunlight=nan")[0]
            report["snapped_status"] = get("/public/lessons/water?sunlight=3.2")[0]
            time.sleep(11)
            codes = [get("/public/lessons/water?sunlight=0")[0] for _ in range(70)]
            report["burst_codes"] = {str(c): codes.count(c) for c in set(codes)}
            report["worker_running_after_everything"] = worker_running(p.pid)
            report["child_processes"] = children(p.pid)
        else:
            report.setdefault("worker_running_after_first", []).append(worker_running(p.pid))
    finally:
        p.terminate(); p.wait(timeout=20)
print(json.dumps(report, indent=1))
