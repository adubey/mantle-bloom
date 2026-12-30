"""Tests for bin/b2_saves.py (#708): the rules that decide what may be deleted, on a fake
bucket, and the B2 request shapes, against a local HTTP stub."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import sys
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "bin" / "b2_saves.py"
spec = importlib.util.spec_from_file_location("b2_saves", SCRIPT)
assert spec is not None and spec.loader is not None
b2 = importlib.util.module_from_spec(spec)
sys.modules["b2_saves"] = b2  # dataclasses looks the module up by name
spec.loader.exec_module(b2)

NOW = 2_000_000_000.0
DAY = 86400


class FakeBucket:
    def __init__(self):
        self.files = {}  # name -> (Remote, bytes)
        self.corrupt_downloads = False
        self.fail_listing = False

    def list_files(self):
        if self.fail_listing:
            raise b2.B2Error(503, "service_unavailable", "down")
        return [remote for remote, _ in self.files.values()]

    def upload(self, path, name, sha1, info):
        remote = b2.Remote(name, path.stat().st_size, sha1, 0, info)
        self.files[name] = (remote, path.read_bytes())
        return remote

    def download(self, name, dest):
        data = self.files[name][1] + (b"x" if self.corrupt_downloads else b"")
        dest.write_bytes(data)
        return hashlib.sha1(data).hexdigest()


def save(directory, name, content=None, age_days=0.0):
    path = directory / name
    path.write_bytes((content or name).encode())
    when = NOW - age_days * DAY
    os.utime(path, (when, when))
    return path


def config(saves_dir, keep_days=14.0, keep_newest=0):
    return b2.Config("id", "key", "bucket", saves_dir, keep_days, keep_newest)


def test_purge_deletes_old_saves_held_by_the_bucket(tmp_path):
    old = save(tmp_path, "mantle-bloom-seed1-1y.bloom", age_days=30)
    recent = save(tmp_path, "mantle-bloom-seed2-1y.bloom", age_days=1)
    bucket = FakeBucket()
    b2.sync(bucket, tmp_path, NOW)

    purged = b2.purge(bucket, config(tmp_path), NOW, dry_run=False, pins=set())

    assert purged == [old]
    assert not old.exists() and recent.exists()
    assert "mantle-bloom-seed1-1y.bloom" in bucket.files


def test_purge_keeps_an_old_save_missing_from_the_bucket(tmp_path):
    old = save(tmp_path, "mantle-bloom-seed1-1y.bloom", age_days=30)
    assert b2.purge(FakeBucket(), config(tmp_path), NOW, dry_run=False, pins=set()) == []
    assert old.exists()


def test_purge_compares_contents_not_names(tmp_path):
    """A same-named, same-sized bucket file isn't a backup of different bytes."""
    old = save(tmp_path, "mantle-bloom-seed1-1y.bloom", content="local!", age_days=30)
    bucket = FakeBucket()
    bucket.files[old.name] = (b2.Remote(old.name, 6, "0" * 40, 0), b"cloud!")
    assert b2.purge(bucket, config(tmp_path), NOW, dry_run=False, pins=set()) == []
    assert old.exists()


def test_purge_deletes_nothing_when_the_listing_fails(tmp_path):
    old = save(tmp_path, "mantle-bloom-seed1-1y.bloom", age_days=30)
    bucket = FakeBucket()
    b2.sync(bucket, tmp_path, NOW)
    bucket.fail_listing = True
    with pytest.raises(b2.B2Error):
        b2.purge(bucket, config(tmp_path), NOW, dry_run=False, pins=set())
    assert old.exists()


def test_purge_honours_dry_run_pins_and_keep_newest(tmp_path):
    names = [f"mantle-bloom-seed{i}-1y.bloom" for i in range(4)]
    paths = [save(tmp_path, name, age_days=30 + i) for i, name in enumerate(names)]
    bucket = FakeBucket()
    b2.sync(bucket, tmp_path, NOW)

    cfg = config(tmp_path, keep_newest=1)
    dry = b2.purge(bucket, cfg, NOW, dry_run=True, pins={names[1]})
    assert dry == paths[2:]
    assert all(path.exists() for path in paths)

    b2.purge(bucket, cfg, NOW, dry_run=False, pins={names[1]})
    assert [path.exists() for path in paths] == [True, True, False, False]


def test_purge_ignores_files_that_are_not_saves(tmp_path):
    other = save(tmp_path, "tax-return.pdf", age_days=400)
    assert b2.purge(FakeBucket(), config(tmp_path), NOW, dry_run=False, pins=set()) == []
    assert other.exists()


def test_an_unreadable_saves_directory_is_an_error_not_an_empty_list(tmp_path, monkeypatch):
    """macOS blocks cron from ~/Downloads; that must not look like having no saves."""

    def denied(_path):
        raise PermissionError("Operation not permitted")

    monkeypatch.setattr(b2.os, "listdir", denied)
    with pytest.raises(PermissionError):
        b2.local_saves(tmp_path)


def test_a_missing_saves_directory_has_no_saves(tmp_path):
    assert b2.local_saves(tmp_path / "absent") == []


def test_sync_skips_a_save_still_being_written(tmp_path):
    save(tmp_path, "mantle-bloom-seed1-1y.bloom", age_days=0)
    bucket = FakeBucket()
    assert b2.sync(bucket, tmp_path, NOW) == 0
    assert bucket.files == {}


def test_sync_uploads_a_save_rewritten_at_the_same_name_and_size(tmp_path):
    first = save(tmp_path, "mantle-bloom-seed1-1y.bloom", content="first", age_days=1)
    bucket = FakeBucket()
    b2.sync(bucket, tmp_path, NOW)
    save(tmp_path, first.name, content="other", age_days=1)

    assert b2.sync(bucket, tmp_path, NOW) == 0

    assert len(bucket.files) == 2
    assert b2.sha1_of(first) in {remote.sha1 for remote in bucket.list_files()}


def test_sync_hashes_an_unchanged_save_once(tmp_path, monkeypatch):
    save(tmp_path, "mantle-bloom-seed1-1y.bloom", age_days=1)
    bucket = FakeBucket()
    hashes = {}
    b2.sync(bucket, tmp_path, NOW, hashes)

    def must_not_hash(_path):
        raise AssertionError("rehashed an unchanged save")

    monkeypatch.setattr(b2, "sha1_of", must_not_hash)
    assert b2.sync(bucket, tmp_path, NOW, hashes) == 0


def test_hash_cache_survives_a_round_trip_and_a_corrupt_file(tmp_path):
    cache = tmp_path / "state" / "hashes.json"
    b2.save_hashes({"a": [1, 2, "sha"]}, cache)
    assert b2.load_hashes(cache) == {"a": [1, 2, "sha"]}
    cache.write_text("not json")
    assert b2.load_hashes(cache) == {}


def test_cron_pushes_before_it_purges_and_a_held_lock_skips_the_run(tmp_path, monkeypatch):
    old = save(tmp_path, "mantle-bloom-seed1-1y.bloom", age_days=30)
    bucket = FakeBucket()
    state = tmp_path / "state"
    monkeypatch.setattr(b2, "STATE_DIR", state)
    monkeypatch.setattr(b2, "LOCK_FILE", state / "lock")
    monkeypatch.setattr(b2, "HASH_CACHE", state / "hashes.json")
    monkeypatch.setattr(b2, "read_pins", set)
    monkeypatch.setattr(b2, "client_for", lambda _cfg: bucket)
    monkeypatch.setattr(b2.time, "time", lambda: NOW)
    cfg = config(tmp_path)

    state.mkdir()
    with (state / "lock").open("w") as lock:
        b2.fcntl.flock(lock, b2.fcntl.LOCK_EX)
        assert b2.cmd_cron(cfg, None) == 0
        assert old.exists() and bucket.files == {}

    assert b2.cmd_cron(cfg, None) == 0
    assert old.name in bucket.files and not old.exists()


def test_env_file_privacy_check(tmp_path):
    env = tmp_path / "b2.env"
    env.write_text("x")
    env.chmod(0o644)
    assert not b2.env_file_is_private(env)
    env.chmod(0o600)
    assert b2.env_file_is_private(env)


def test_push_keeps_different_saves_with_one_name_apart(tmp_path):
    first = save(tmp_path, "mantle-bloom-seed1-1y.bloom", content="first")
    bucket = FakeBucket()
    remotes = []
    b2.push_file(bucket, first, remotes)
    second = save(tmp_path, "mantle-bloom-seed1-1y.bloom", content="other")
    b2.push_file(bucket, second, remotes)
    assert len(bucket.files) == 2


def test_push_skips_an_exact_duplicate_under_another_name(tmp_path):
    first = save(tmp_path, "mantle-bloom-seed1-1y.bloom", content="same")
    copy = save(tmp_path, "mantle-bloom-seed1-1y(1).bloom", content="same")
    bucket = FakeBucket()
    remotes = []
    b2.push_file(bucket, first, remotes)
    b2.push_file(bucket, copy, remotes)
    assert list(bucket.files) == [first.name]


def test_pull_rejects_a_corrupt_download_and_leaves_nothing(tmp_path):
    source = save(tmp_path, "mantle-bloom-seed1-1y.bloom")
    bucket = FakeBucket()
    b2.push_file(bucket, source, [])
    dest_dir = tmp_path / "elsewhere"
    bucket.corrupt_downloads = True
    with pytest.raises(ValueError, match="SHA-1"):
        b2.pull(bucket, source.name, dest_dir)
    assert list(dest_dir.iterdir()) == []


def test_pull_never_overwrites_different_contents(tmp_path):
    source = save(tmp_path, "mantle-bloom-seed1-1y.bloom", content="cloud")
    bucket = FakeBucket()
    b2.push_file(bucket, source, [])
    save(tmp_path, source.name, content="local")
    with pytest.raises(ValueError, match="different contents"):
        b2.pull(bucket, source.name, tmp_path)
    assert source.read_text() == "local"


def test_pull_keeps_a_bucket_name_inside_the_saves_directory(tmp_path):
    source = save(tmp_path, "mantle-bloom-seed1-1y.bloom")
    bucket = FakeBucket()
    bucket.upload(source, "../../escape.bloom", b2.sha1_of(source), {})
    dest_dir = tmp_path / "saves"
    assert b2.pull(bucket, "../../escape.bloom", dest_dir) == dest_dir / "escape.bloom"


def test_metadata_reads_name_and_manifest(tmp_path):
    path = tmp_path / "mantle-bloom-seed42-1500000y.bloom"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("manifest.json", json.dumps({"version": 5, "name": "Gliese b"}))
    info = b2.save_metadata(path, note="n" * 1000, machine="studio")
    assert info["seed"] == "42"
    assert info["sim_years"] == "1500000"
    assert info["format_version"] == "5"
    assert info["world_name"] == "Gliese b"
    assert info["machine"] == "studio"
    assert len(info["note"]) == b2.MAX_NOTE_CHARS


def test_metadata_tolerates_a_pickled_save(tmp_path):
    path = save(tmp_path, "mantle-bloom-seed42-1500000y.mbworld")
    info = b2.save_metadata(path, machine="studio")
    assert info["kind"] == "mbworld"
    assert "format_version" not in info


def test_catalog_marks_where_each_file_lives():
    remotes = [
        b2.Remote("both.bloom", 3, "a" * 40, 1000, {"machine": "studio"}),
        b2.Remote("cloud.bloom", 3, "b" * 40, 2000),
    ]
    local = {"both.bloom": (3, "a" * 40), "local.bloom": (3, "c" * 40)}
    rows = b2.catalog(remotes, local, {"both.bloom"})
    where = {row["name"]: row["where"] for row in rows}
    assert where == {"both.bloom": "both", "cloud.bloom": "cloud", "local.bloom": "local"}
    assert next(row for row in rows if row["name"] == "both.bloom")["pinned"]


def test_catalog_does_not_call_equal_name_and_size_a_backup():
    remotes = [b2.Remote("save.bloom", 3, "a" * 40, 1000)]
    rows = b2.catalog(remotes, {"save.bloom": (3, "b" * 40)}, set())
    assert sorted(row["where"] for row in rows) == ["cloud", "local"]


def test_config_reads_the_env_file_and_the_environment_wins(tmp_path):
    env = tmp_path / "b2.env"
    env.write_text("# comment\nB2_APPLICATION_KEY_ID=fromfile\nB2_BUCKET=bucket\n")
    cfg = b2.load_config({"B2_BUCKET": "fromenv", "MANTLE_BLOOM_SAVES_DIR": "/x"}, env)
    assert (cfg.key_id, cfg.bucket, cfg.saves_dir) == ("fromfile", "fromenv", Path("/x"))
    assert b2.missing_settings(cfg) == ["B2_APPLICATION_KEY"]


def test_cron_prefers_the_system_python_over_a_venv(monkeypatch):
    monkeypatch.setattr(b2, "SYSTEM_PYTHON", sys.executable)
    assert b2.stable_python() == sys.executable


def test_cron_without_a_system_python_uses_the_interpreter_behind_a_venv(monkeypatch):
    monkeypatch.setattr(b2, "SYSTEM_PYTHON", "/nonexistent/python3")
    monkeypatch.setattr(b2.sys, "executable", "/worktree/.venv/bin/python3")
    monkeypatch.setattr(b2.sys, "_base_executable", "/base/python3", raising=False)
    assert b2.stable_python() == "/base/python3"


def test_cron_line_replacement_keeps_other_jobs():
    existing = "0 1 * * * backup\n" + b2.cron_line("/py", Path("/s.py"), Path("/l"))
    assert b2.without_cron_line(existing) == "0 1 * * * backup\n"


class Stub(BaseHTTPRequestHandler):
    """Just enough of B2's native API, recording every request."""

    requests: list = []
    stored: dict = {}
    fail_next_upload = False
    bucket_type = "allPrivate"
    versions: list = []  # pages of b2_list_file_versions

    def log_message(self, *_args):
        pass

    def reply(self, body, status=200):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def base(self):
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def do_GET(self):
        Stub.requests.append((self.path, dict(self.headers), b""))
        if self.path.endswith("b2_authorize_account"):
            self.reply(
                {
                    "accountId": "acct",
                    "authorizationToken": "token",
                    "apiInfo": {"storageApi": {"apiUrl": self.base(), "downloadUrl": self.base()}},
                }
            )
        else:
            self.reply(Stub.stored.get(self.path, b""))

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        Stub.requests.append((self.path, dict(self.headers), body))
        if self.path.endswith("b2_list_buckets"):
            self.reply({"buckets": [{"bucketId": "bid", "bucketType": Stub.bucket_type}]})
        elif self.path.endswith("b2_list_file_versions"):
            self.reply(Stub.versions.pop(0))
        elif self.path.endswith("b2_delete_file_version"):
            self.reply({})
        elif self.path.endswith("b2_get_upload_url"):
            self.reply({"uploadUrl": f"{self.base()}/upload", "authorizationToken": "up"})
        elif self.path.endswith("b2_list_file_names"):
            self.reply({"files": [], "nextFileName": None})
        elif self.path == "/upload":
            if Stub.fail_next_upload:
                Stub.fail_next_upload = False
                self.reply({"code": "service_unavailable", "message": "busy"}, 503)
                return
            self.reply(
                {
                    "fileName": self.headers["X-Bz-File-Name"].replace("%28", "("),
                    "contentLength": len(body),
                    "contentSha1": self.headers["X-Bz-Content-Sha1"],
                    "uploadTimestamp": 1000,
                    "fileInfo": {"machine": self.headers["X-Bz-Info-machine"]},
                }
            )


@pytest.fixture
def client(monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    Stub.requests, Stub.stored, Stub.fail_next_upload = [], {}, False
    Stub.bucket_type, Stub.versions = "allPrivate", []
    monkeypatch.setattr(b2.time, "sleep", lambda _seconds: None)
    yield b2.B2("id", "secret", "bucket", api_url=f"http://127.0.0.1:{server.server_address[1]}")
    server.shutdown()
    server.server_close()


def test_wire_upload_sends_the_headers_b2_requires(client, tmp_path):
    path = save(tmp_path, "mantle-bloom-seed1-1y(1).bloom", content="bytes")
    sha1 = b2.sha1_of(path)

    remote = client.upload(path, path.name, sha1, {"machine": "my studio"})

    assert remote.sha1 == sha1 and remote.size == 5
    url, headers, body = Stub.requests[-1]
    assert (url, body) == ("/upload", b"bytes")
    assert headers["Authorization"] == "up"
    assert headers["X-Bz-File-Name"] == "saves/mantle-bloom-seed1-1y%281%29.bloom"
    assert headers["X-Bz-Content-Sha1"] == sha1
    assert headers["Content-Length"] == "5"
    assert headers["X-Bz-Info-Machine"] == "my%20studio"
    assert "Transfer-Encoding" not in headers


def test_wire_upload_gets_a_new_url_after_a_503(client, tmp_path):
    path = save(tmp_path, "mantle-bloom-seed1-1y.bloom")
    Stub.fail_next_upload = True
    client.upload(path, path.name, b2.sha1_of(path), {"machine": "studio"})
    urls = [request[0] for request in Stub.requests]
    assert sum(url.endswith("b2_get_upload_url") for url in urls) == 2


def test_wire_authorizes_with_basic_auth_on_api_v4_and_finds_the_bucket(client):
    assert client.type_of_bucket() == "allPrivate"
    url, headers, _ = Stub.requests[0]
    assert url == "/b2api/v4/b2_authorize_account"
    assert headers["Authorization"] == "Basic aWQ6c2VjcmV0"  # id:secret
    assert json.loads(Stub.requests[1][2]) == {"accountId": "acct", "bucketName": "bucket"}


def test_wire_download_authorizes_and_hashes_what_arrived(client, tmp_path):
    Stub.stored["/file/bucket/saves/a%20b.bloom"] = b"payload"
    dest = tmp_path / "out"
    assert client.download("a b.bloom", dest) == hashlib.sha1(b"payload").hexdigest()
    assert dest.read_bytes() == b"payload"
    assert Stub.requests[-1][1]["Authorization"] == "token"


def public_refused(call):
    Stub.bucket_type = "allPublic"
    with pytest.raises(b2.B2Error, match="bucket_not_private"):
        call()
    assert not any(request[0] == "/upload" for request in Stub.requests)


def test_wire_upload_refuses_a_public_bucket(client, tmp_path):
    path = save(tmp_path, "mantle-bloom-seed1-1y.bloom")
    public_refused(lambda: client.upload(path, path.name, b2.sha1_of(path), {"machine": "m"}))


def test_wire_listing_refuses_a_public_bucket_so_sync_and_cron_stop(client, tmp_path):
    save(tmp_path, "mantle-bloom-seed1-1y.bloom", age_days=1)
    public_refused(lambda: b2.sync(client, tmp_path, NOW))


def test_wire_delete_removes_every_version_across_pages(client):
    key = "saves/a.bloom"
    Stub.versions = [
        {
            "files": [{"fileName": key, "fileId": "1"}, {"fileName": key, "fileId": "2"}],
            "nextFileName": key,
            "nextFileId": "3",
        },
        {
            "files": [{"fileName": key, "fileId": "3"}, {"fileName": key + ".bak", "fileId": "4"}],
            "nextFileName": None,
        },
    ]

    assert client.delete("a.bloom") == 3

    bodies = [json.loads(body) for url, _, body in Stub.requests if "file_versions" in url]
    assert "startFileId" not in bodies[0]
    assert bodies[1]["startFileId"] == "3"
    deleted = [
        json.loads(body)["fileId"] for url, _, body in Stub.requests if "delete_file_version" in url
    ]
    assert deleted == ["1", "2", "3"]


def test_wire_delete_still_works_on_a_public_bucket(client):
    Stub.bucket_type = "allPublic"
    Stub.versions = [{"files": [{"fileName": "saves/a.bloom", "fileId": "1"}]}]
    assert client.delete("a.bloom") == 1


def converted(name, sha1, legacy_name, legacy_sha1):
    """A bucket file `bin/convert_saves.py` uploaded: new bytes, old identity in file info."""
    return b2.Remote(name, 10, sha1, 0, {"legacy_name": legacy_name, "legacy_sha1": legacy_sha1})


def test_a_converted_file_answers_to_its_legacy_name_and_sha1():
    remotes = [converted("a.bloom", "new1", "a.mbworld", "old1"), b2.Remote("b.bloom", 1, "new2", 0, {})]
    assert b2.resolve_remote(remotes, "a.bloom").name == "a.bloom"
    assert b2.resolve_remote(remotes, "a.mbworld").name == "a.bloom"
    assert b2.resolve_remote(remotes, "old1").name == "a.bloom"
    assert b2.resolve_remote(remotes, "new2").name == "b.bloom"
    with pytest.raises(ValueError, match="not in the bucket"):
        b2.resolve_remote(remotes, "nope")


def test_pull_by_legacy_name_fetches_the_bloom(tmp_path):
    bucket = FakeBucket()
    (tmp_path / "src").mkdir()
    source = save(tmp_path / "src", "x.bloom", "bloom bytes")
    sha1 = hashlib.sha1(source.read_bytes()).hexdigest()
    bucket.files["x.bloom"] = (converted("x.bloom", sha1, "x.mbworld", "old"), source.read_bytes())
    dest = b2.pull(bucket, "x.mbworld", tmp_path / "dest")
    assert dest.name == "x.bloom"


def test_sync_does_not_reupload_a_legacy_save_whose_bloom_is_in_the_bucket(tmp_path):
    bucket = FakeBucket()
    old = save(tmp_path, "mantle-bloom-seed1-1y.mbworld", "pickle bytes", age_days=1)
    legacy = hashlib.sha1(old.read_bytes()).hexdigest()
    bucket.files["mantle-bloom-seed1-1y.bloom"] = (
        converted("mantle-bloom-seed1-1y.bloom", "new", old.name, legacy),
        b"",
    )
    assert b2.sync(bucket, tmp_path, NOW) == 0
    assert list(bucket.files) == ["mantle-bloom-seed1-1y.bloom"]


def test_purge_counts_a_converted_bloom_as_the_legacy_copy(tmp_path):
    bucket = FakeBucket()
    old = save(tmp_path, "mantle-bloom-seed1-1y.mbworld", "pickle bytes", age_days=30)
    legacy = hashlib.sha1(old.read_bytes()).hexdigest()
    bucket.files["x.bloom"] = (converted("x.bloom", "new", old.name, legacy), b"")
    assert b2.purge(bucket, config(tmp_path), NOW, False, set()) == [old]


def test_catalog_shows_a_legacy_save_as_held_by_its_converted_bloom():
    remote = converted("a.bloom", "new", "a.mbworld", "old")
    rows = b2.catalog([remote], {"a.mbworld": (5, "old")}, set())
    assert [(row["name"], row["where"]) for row in rows] == [("a.bloom", "both")]


def test_catalog_shows_a_pin_placed_under_the_legacy_name():
    remote = converted("a.bloom", "new", "a.mbworld", "old")
    assert b2.catalog([remote], {}, {"a.mbworld"})[0]["pinned"] is True
    assert b2.catalog([remote], {}, set())[0]["pinned"] is False


def test_default_saves_dir_and_quoted_env_expansion(tmp_path):
    default_cfg = b2.load_config({}, tmp_path / "absent.env")
    assert default_cfg.saves_dir == Path.home() / "Documents" / "Mantle-Bloom Saves"

    env = tmp_path / "b2.env"
    env.write_text('MANTLE_BLOOM_SAVES_DIR="$HOME/Documents/Mantle-Bloom Saves"\n')
    cfg = b2.load_config({"HOME": str(tmp_path)}, env)
    assert cfg.saves_dir == tmp_path / "Documents" / "Mantle-Bloom Saves"

    env_single = tmp_path / "b2_single.env"
    env_single.write_text("MANTLE_BLOOM_SAVES_DIR='~/Documents/Mantle-Bloom Saves'\n")
    cfg_single = b2.load_config({}, env_single)
    assert cfg_single.saves_dir == Path.home() / "Documents" / "Mantle-Bloom Saves"


def test_migrate_saves_preserves_mtimes_and_sidecars(tmp_path):
    src = tmp_path / "Downloads"
    dest = tmp_path / "Documents" / "Mantle-Bloom Saves"
    src.mkdir()
    s1 = save(src, "mantle-bloom-seed1-1y.bloom", "world1", age_days=10)
    orig_mtime = s1.stat().st_mtime
    (src / "LEGACY_HASHES.json").write_text("{}")
    (src / "SHA256SUMS").write_text("abc  mantle-bloom-seed1-1y.bloom\n")
    (src / "unrelated.pdf").write_text("keep")

    dry = b2.migrate_saves(src, dest, dry_run=True)
    assert len(dry) == 3 and s1.exists() and not dest.exists()

    moved = b2.migrate_saves(src, dest, dry_run=False)
    assert len(moved) == 3
    assert not s1.exists()
    assert (dest / s1.name).stat().st_mtime == pytest.approx(orig_mtime, abs=1.0)
    assert (dest / "LEGACY_HASHES.json").is_file()
    assert (dest / "SHA256SUMS").is_file()
    assert (src / "unrelated.pdf").is_file()


def test_adopt_downloads_moves_only_settled_non_conflicting_saves(tmp_path):
    dl = tmp_path / "Downloads"
    saves = tmp_path / "Saves"
    dl.mkdir()
    settled = save(dl, "mantle-bloom-seed1-1y.bloom", "newsave", age_days=1)
    fresh = save(dl, "mantle-bloom-seed2-1y.bloom", "writing", age_days=0)
    moved = b2.adopt_downloads(dl, saves, NOW)
    assert moved == [saves / settled.name]
    assert not settled.exists() and (saves / settled.name).is_file()
    assert fresh.exists()


def test_purge_ignores_corpus_subdirectory_and_caches_by_relative_path(tmp_path):
    corpus_dir = tmp_path / "corpus" / "v1"
    corpus_dir.mkdir(parents=True)
    corpus_file = save(corpus_dir, "mantle-bloom-seed1-0y-d1.bloom", "corpus", age_days=60)
    top_file = save(tmp_path, "mantle-bloom-seed1-0y-d1.bloom", "top", age_days=60)
    bucket = FakeBucket()
    b2.push_file(bucket, corpus_file, [])
    b2.push_file(bucket, top_file, [])

    purged = b2.purge(bucket, config(tmp_path, keep_newest=0), NOW, False, set())
    assert purged == [top_file]
    assert corpus_file.exists() and not top_file.exists()

    hashes: dict = {}
    b2.cached_sha1(corpus_file, hashes, root=tmp_path)
    assert "corpus/v1/mantle-bloom-seed1-0y-d1.bloom" in hashes


def test_resolve_cohort_push_corpus_and_prune_remote(tmp_path, monkeypatch, capsys):
    saves_dir = tmp_path / "Mantle-Bloom Saves"
    corpus_dir = saves_dir / "corpus" / "v1"
    corpus_dir.mkdir(parents=True)
    s1 = save(corpus_dir, "mantle-bloom-seed10-0y-d1.bloom", "c1")
    s1_sha1 = b2.sha1_of(s1)
    manifest_dir = tmp_path / "manifests"
    manifest_dir.mkdir()
    manifest_path = manifest_dir / "v1.json"
    manifest_path.write_text(
        json.dumps(
            {
                "corpus_id": "v1",
                "worlds": [
                    {
                        "filename": s1.name,
                        "age_bucket": "t0",
                        "node_density": 1,
                        "cohorts": ["eval20", "smoke"],
                        "sha1": "",
                        "bucket_name": "",
                    }
                ],
            }
        )
    )
    bucket = FakeBucket()
    cfg = config(saves_dir)
    assert b2.push_corpus(bucket, cfg, manifest_path) == 1
    updated = json.loads(manifest_path.read_text())
    assert updated["worlds"][0]["sha1"] == s1_sha1
    assert updated["worlds"][0]["bucket_name"] == s1.name

    # Delete local file and verify resolve / pull-cohort fetches it with stdout-only path output
    s1.unlink()
    monkeypatch.setattr(b2, "load_config", lambda: cfg)
    monkeypatch.setattr(b2, "client_for", lambda _cfg: bucket)
    capsys.readouterr()
    assert b2.main(["resolve", "smoke", "--manifest", str(manifest_path)]) == 0
    out_lines = capsys.readouterr().out.strip().splitlines()
    assert out_lines == [str(corpus_dir / s1.name)]
    assert s1.is_file()

    # Prune remote: protects manifest SHA-1 and recent files, deletes only old unreferenced
    old_remote = b2.Remote("old.bloom", 10, "oldsha", int((NOW - 90 * DAY) * 1000))
    recent_remote = b2.Remote("recent.bloom", 10, "recentsha", int((NOW - 2 * DAY) * 1000))
    corpus_old_remote = b2.Remote(s1.name, 10, s1_sha1, int((NOW - 90 * DAY) * 1000))
    remotes = [old_remote, recent_remote, corpus_old_remote]

    class PruneBucket(FakeBucket):
        def __init__(self):
            super().__init__()
            self.deleted: list[str] = []

        def list_files(self):
            return list(remotes)

        def delete(self, name):
            self.deleted.append(name)
            return 1

    pb = PruneBucket()
    protected = b2.all_manifest_sha1s(manifest_dir)
    dry = b2.prune_remote(pb, protected, NOW, older_than_days=30, dry_run=True)
    assert [r.name for r in dry] == ["old.bloom"] and pb.deleted == []
    real = b2.prune_remote(pb, protected, NOW, older_than_days=30, dry_run=False)
    assert [r.name for r in real] == ["old.bloom"] and pb.deleted == ["old.bloom"]


def test_doctor_checks_tcc_icloud_and_delete_files_capability(tmp_path, monkeypatch, capsys):
    saves_dir = tmp_path / "Documents" / "Mantle-Bloom Saves"
    saves_dir.mkdir(parents=True)
    (saves_dir / "x.icloud").write_text("")
    env_file = tmp_path / "b2.env"
    env_file.write_text("B2_APPLICATION_KEY_ID=id\nB2_APPLICATION_KEY=secret\nB2_BUCKET=b\n")
    env_file.chmod(0o600)

    class CapClient(FakeBucket):
        capabilities = {"listFiles", "readFiles", "writeFiles", "deleteFiles"}

        def type_of_bucket(self):
            return "allPrivate"

    monkeypatch.setattr(b2, "ENV_FILE", env_file)
    monkeypatch.setattr(b2, "client_for", lambda _cfg: CapClient())
    rc = b2.cmd_doctor(config(saves_dir), None)
    assert rc == 0
    out = capsys.readouterr().out
    assert "deleteFiles=yes" in out
    assert ".icloud placeholder files found" in out
    assert not (saves_dir / "corpus").exists()


def test_manifest_version_sort_empty_manifest_guard_note_protection_and_partial_push(tmp_path, monkeypatch):
    # Natural sort puts v10 after v2
    mdir = tmp_path / "manifests"
    mdir.mkdir()
    (mdir / "v2.json").write_text(json.dumps({"corpus_id": "v2", "worlds": []}))
    (mdir / "v10.json").write_text(json.dumps({"corpus_id": "v10", "worlds": []}))
    assert b2.latest_corpus_manifest(mdir) == mdir / "v10.json"

    # Empty manifest dir refuses prune-remote --yes without --allow-no-manifests
    empty_mdir = tmp_path / "empty_manifests"
    empty_mdir.mkdir()
    monkeypatch.setattr(b2, "load_config", lambda: config(tmp_path))
    monkeypatch.setattr(b2, "client_for", lambda _cfg: FakeBucket())
    with pytest.raises(SystemExit, match="0 corpus manifests"):
        b2.main(["prune-remote", "--older-than-days", "30", "--manifest-dir", str(empty_mdir), "--yes"])

    # Note-bearing remote saves stay protected even when not in manifest
    note_old = b2.Remote("noted.bloom", 10, "s1", int((NOW - 90 * DAY) * 1000), info={"note": "keep me"})
    plain_old = b2.Remote("plain.bloom", 10, "s2", int((NOW - 90 * DAY) * 1000))
    assert [r.name for r in b2.prune_remote_candidates([note_old, plain_old], set(), NOW, 30)] == ["plain.bloom"]

    # push_corpus skips unbuilt saves cleanly (supports partial --cohort smoke builds)
    saves_dir = tmp_path / "saves"
    corpus_dir = saves_dir / "corpus" / "v10"
    corpus_dir.mkdir(parents=True)
    built = save(corpus_dir, "mantle-bloom-seed1-0y-d1.bloom", "built")
    built_sha1 = b2.sha1_of(built)
    mpath = mdir / "v10.json"
    mpath.write_text(
        json.dumps(
            {
                "corpus_id": "v10",
                "worlds": [
                    {"filename": built.name, "cohorts": ["eval20", "smoke"], "sha1": "", "bucket_name": ""},
                    {"filename": "mantle-bloom-seed2-0y-d1.bloom", "cohorts": ["heldout"], "sha1": "", "bucket_name": ""},
                ],
            }
        )
    )
    bucket = FakeBucket()
    assert b2.push_corpus(bucket, config(saves_dir), mpath) == 1
    manifest_after = json.loads(mpath.read_text())
    assert manifest_after["worlds"][0]["sha1"] == built_sha1
    assert manifest_after["worlds"][1]["sha1"] == ""

    # _find_local_save and resolve_save skip .ckpt.bloom/.part and reuse SHA-1 cache
    (corpus_dir / "mantle-bloom-seed2-0y-d1.bloom.ckpt.bloom").write_bytes(b"ckpt")
    assert b2._find_local_save(saves_dir, "mantle-bloom-seed2-0y-d1.bloom.ckpt.bloom") is None
    hashes: dict = {}
    calls: list[Path] = []
    real_sha1 = b2.sha1_of
    monkeypatch.setattr(b2, "sha1_of", lambda p: calls.append(p) or real_sha1(p))
    assert b2.resolve_save(lambda: bucket, config(saves_dir), "smoke", mpath, hashes=hashes) == [built]
    assert len(calls) == 1
    assert b2.resolve_save(lambda: bucket, config(saves_dir), "smoke", mpath, hashes=hashes) == [built]
    assert len(calls) == 1


def test_adopt_unlinks_identical_duplicate_and_migrate_skips_foreign_sha256sums(tmp_path):
    dl = tmp_path / "Downloads"
    saves_dir = tmp_path / "Saves"
    dl.mkdir()
    saves_dir.mkdir()
    dup = save(dl, "mantle-bloom-seed1-1y.bloom", "identical", age_days=2)
    save(saves_dir, "mantle-bloom-seed1-1y.bloom", "identical", age_days=2)
    moved = b2.adopt_downloads(dl, saves_dir, NOW)
    assert moved == []
    assert not dup.exists()

    (dl / "SHA256SUMS").write_text("deadbeef  unrelated-distro.iso\n")
    assert b2.migrate_saves(dl, saves_dir) == []
    assert (dl / "SHA256SUMS").is_file()


def test_retention_protects_versions_even_without_notes_or_active_pins(monkeypatch, tmp_path):
    protected = b2._lesson_objects()
    import lesson_earth_inputs as earth

    pins, versions = earth.registry()
    pins = dict.fromkeys(pins, pins["ice-sea"])
    monkeypatch.setattr(earth, "MANIFEST", tmp_path / "manifest.json")
    earth.MANIFEST.write_text(json.dumps({"versions": versions, "pins": pins}))
    remotes = [b2.Remote(name, 42, "1" * 40, 0) for name in protected]
    assert remotes and not b2.prune_remote_candidates(remotes, set(), NOW, 30)
    earth.MANIFEST.write_text("invalid")
    with pytest.raises(ValueError):
        b2.prune_remote_candidates(remotes, set(), NOW, 30)


def test_named_delete_refuses_every_registered_earth_before_connecting(monkeypatch):
    from argparse import Namespace

    monkeypatch.setattr(b2, "client_for", lambda _: pytest.fail("contacted B2"))
    for name in b2._lesson_objects():
        with pytest.raises(SystemExit, match="reviewed lesson version"):
            b2.cmd_delete_remote(None, Namespace(name=name, yes=True))
