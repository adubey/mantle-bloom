"""Memory readings for the hosted service (#1229).

Railway's Metrics tab doesn't say whether it samples a process's resident set or the container's
cgroup, so the hosted entry point reports both: the public process, the private simulation
worker, and the container. Reading them never starts the worker, so a measurement doesn't change
what it measures. Everything comes from `/proc` and the cgroup files, so off Linux the figures
are null rather than wrong.
"""

from __future__ import annotations

import time
from pathlib import Path

_PROC = Path("/proc")
_CGROUP = Path("/sys/fs/cgroup")
_STARTED = time.monotonic()
_KIB = 1024


def _text(path: Path) -> str | None:
    try:
        return path.read_text()
    except OSError:
        return None


def _int(path: Path) -> int | None:
    """A cgroup file holding one integer; None if absent or "max" (no limit)."""
    text = _text(path)
    if text is None:
        return None
    try:
        return int(text.strip())
    except ValueError:
        return None


def _keyed(path: Path) -> dict[str, int]:
    """A "name value" per line file such as memory.stat."""
    found: dict[str, int] = {}
    for line in (_text(path) or "").splitlines():
        name, _, value = line.partition(" ")
        try:
            found[name] = int(value)
        except ValueError:
            continue
    return found


def process_memory(pid: int | str = "self") -> dict | None:
    """Resident set and its high-water mark for one process, in bytes; None if it is gone."""
    text = _text(_PROC / str(pid) / "status")
    if text is None:
        return None
    figures = {}
    for line in text.splitlines():
        name, _, rest = line.partition(":")
        if name in ("VmRSS", "VmHWM"):
            try:
                figures[name] = int(rest.split()[0]) * _KIB
            except (ValueError, IndexError):
                continue
    if "VmRSS" not in figures:
        return None
    return {"pid": int(pid) if pid != "self" else None, "rss_bytes": figures["VmRSS"],
            "peak_rss_bytes": figures.get("VmHWM")}


def container_memory() -> dict:
    """The container's cgroup, in bytes. `used_bytes` is what the limit is enforced against, so
    it counts page cache as well as the processes' own memory; `anon_bytes` is the latter. On
    cgroup v1 it is the kernel's `rss`, which also counts swap cache (zero unless the host swaps)."""
    if (_CGROUP / "memory.current").exists():  # cgroup v2
        stat = _keyed(_CGROUP / "memory.stat")
        return {
            "cgroup": "v2",
            "used_bytes": _int(_CGROUP / "memory.current"),
            "peak_bytes": _int(_CGROUP / "memory.peak"),
            "limit_bytes": _int(_CGROUP / "memory.max"),
            "anon_bytes": stat.get("anon"),
            "file_bytes": stat.get("file"),
        }
    legacy = _CGROUP / "memory"  # cgroup v1
    if (legacy / "memory.usage_in_bytes").exists():
        stat = _keyed(legacy / "memory.stat")
        limit = _int(legacy / "memory.limit_in_bytes")
        return {
            "cgroup": "v1",
            "used_bytes": _int(legacy / "memory.usage_in_bytes"),
            "peak_bytes": _int(legacy / "memory.max_usage_in_bytes"),
            # v1 reports "no limit" as a number near 2**63.
            "limit_bytes": limit if limit is not None and limit < 1 << 60 else None,
            "anon_bytes": stat.get("rss"),
            "file_bytes": stat.get("cache"),
        }
    return {"cgroup": None, "used_bytes": None, "peak_bytes": None, "limit_bytes": None,
            "anon_bytes": None, "file_bytes": None}


def snapshot(worker) -> dict:
    """Every reading at once. `worker` is the `HostedWorker`; it is only inspected, never woken."""
    worker_memory = {"running": worker.running, "ready": worker.ready, "generation": worker.generation}
    if worker.running and worker.process is not None:
        worker_memory.update(process_memory(worker.process.pid) or {})
    return {
        "uptime_s": round(time.monotonic() - _STARTED, 1),
        "container": container_memory(),
        "public": process_memory(),
        "worker": worker_memory,
    }
