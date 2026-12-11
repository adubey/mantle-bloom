"""The hosted memory readings (#1229)."""

from types import SimpleNamespace

from app import memory_probe


def _proc(root, pid, rss_kib, hwm_kib):
    status = root / str(pid) / "status"
    status.parent.mkdir(parents=True)
    status.write_text(f"Name:\tpython\nVmHWM:\t{hwm_kib} kB\nVmRSS:\t{rss_kib} kB\nThreads:\t3\n")


def test_process_memory_reads_resident_and_peak_in_bytes(tmp_path, monkeypatch):
    monkeypatch.setattr(memory_probe, "_PROC", tmp_path)
    _proc(tmp_path, "self", 100, 150)
    _proc(tmp_path, 42, 2, 3)
    assert memory_probe.process_memory() == {"pid": None, "rss_bytes": 102_400, "peak_rss_bytes": 153_600}
    assert memory_probe.process_memory(42) == {"pid": 42, "rss_bytes": 2048, "peak_rss_bytes": 3072}
    assert memory_probe.process_memory(43) is None


def test_container_memory_reads_cgroup_v2_and_treats_max_as_no_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(memory_probe, "_CGROUP", tmp_path)
    (tmp_path / "memory.current").write_text("5000\n")
    (tmp_path / "memory.peak").write_text("7000\n")
    (tmp_path / "memory.max").write_text("max\n")
    (tmp_path / "memory.stat").write_text("anon 3000\nfile 1500\nkernel 9\n")
    assert memory_probe.container_memory() == {
        "cgroup": "v2", "used_bytes": 5000, "peak_bytes": 7000, "limit_bytes": None,
        "anon_bytes": 3000, "file_bytes": 1500,
    }
    (tmp_path / "memory.max").write_text("8000\n")
    assert memory_probe.container_memory()["limit_bytes"] == 8000


def test_container_memory_reads_cgroup_v1(tmp_path, monkeypatch):
    monkeypatch.setattr(memory_probe, "_CGROUP", tmp_path)
    legacy = tmp_path / "memory"
    legacy.mkdir()
    (legacy / "memory.usage_in_bytes").write_text("4000\n")
    (legacy / "memory.max_usage_in_bytes").write_text("6000\n")
    (legacy / "memory.limit_in_bytes").write_text("9223372036854771712\n")
    (legacy / "memory.stat").write_text("rss 2500\ncache 1000\n")
    assert memory_probe.container_memory() == {
        "cgroup": "v1", "used_bytes": 4000, "peak_bytes": 6000, "limit_bytes": None,
        "anon_bytes": 2500, "file_bytes": 1000,
    }


def test_off_linux_every_figure_is_null(tmp_path, monkeypatch):
    monkeypatch.setattr(memory_probe, "_PROC", tmp_path)
    monkeypatch.setattr(memory_probe, "_CGROUP", tmp_path)
    assert memory_probe.process_memory() is None
    assert set(memory_probe.container_memory().values()) == {None}


def test_snapshot_reads_the_worker_only_while_it_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(memory_probe, "_PROC", tmp_path)
    monkeypatch.setattr(memory_probe, "_CGROUP", tmp_path)
    _proc(tmp_path, "self", 10, 10)
    _proc(tmp_path, 7, 400, 500)
    asleep = SimpleNamespace(running=False, ready=False, generation=2, process=None)
    assert memory_probe.snapshot(asleep)["worker"] == {"running": False, "ready": False, "generation": 2}
    awake = SimpleNamespace(running=True, ready=True, generation=3, process=SimpleNamespace(pid=7))
    worker = memory_probe.snapshot(awake)["worker"]
    assert worker["rss_bytes"] == 409_600 and worker["peak_rss_bytes"] == 512_000 and worker["pid"] == 7


def test_an_unparseable_status_line_is_skipped_not_fatal(tmp_path, monkeypatch):
    monkeypatch.setattr(memory_probe, "_PROC", tmp_path)
    (tmp_path / "self").mkdir()
    (tmp_path / "self" / "status").write_text("VmHWM:\t?? kB\nVmRSS:\t8 kB\n")
    assert memory_probe.process_memory() == {"pid": None, "rss_bytes": 8192, "peak_rss_bytes": None}
