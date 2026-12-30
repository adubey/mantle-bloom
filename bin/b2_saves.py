#!/usr/bin/env python3
"""Keep Mantle-Bloom saves in a private Backblaze B2 bucket across machines (#708, #1142).

Recent saves live in the local saves directory and in the bucket. Older local copies are
purged once the bucket is confirmed to hold them; corpus saves under `corpus/` and
handoff captures stay untouched. See .agents/skills/b2-saves/SKILL.md for the procedure.

    bin/b2_saves.py doctor                  # check credentials, TCC/iCloud, deleteFiles and cron
    bin/b2_saves.py list [--json]           # every file, local and in the bucket
    bin/b2_saves.py push FILE [--note TEXT]
    bin/b2_saves.py pull NAME [--dest DIR]
    bin/b2_saves.py resolve NAME_OR_COHORT  # print local path(s), pulling from B2 if absent
    bin/b2_saves.py pull-cohort COHORT      # fetch smoke|eval20|heldout|all corpus saves
    bin/b2_saves.py push-corpus MANIFEST    # upload corpus saves & record bucket names
    bin/b2_saves.py prune-remote --older-than-days N [--yes]
    bin/b2_saves.py migrate [--from DIR] [--dry-run]
    bin/b2_saves.py sync                    # adopt Downloads & push saves the bucket lacks
    bin/b2_saves.py purge [--dry-run]       # delete old local copies that are in the bucket
    bin/b2_saves.py pin NAME | unpin NAME   # exempt a local save from purge, on this machine
    bin/b2_saves.py delete-remote NAME --yes
    bin/b2_saves.py cron                    # sync then purge; what the cron job runs
    bin/b2_saves.py install-cron | uninstall-cron

Standard library only, so it runs on any machine without a worktree or venv. Credentials
come from ~/.config/mantle-bloom/b2.env (KEY=value lines) or the environment, never from the
repo. The local directory defaults to MANTLE_BLOOM_SAVES_DIR (`$HOME/Documents/Mantle-Bloom Saves`),
outside Git.

Metadata is B2 file info, stored with each file, so one listing shows everything on any
machine and there's no shared catalog for two machines to race on.
"""

from __future__ import annotations

import argparse
import base64
import fcntl
import fnmatch
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

API_URL = "https://api.backblazeb2.com"
API_VERSION = "b2api/v4"
REMOTE_PREFIX = "saves/"
SAVE_PATTERNS = ("mantle-bloom-*.bloom", "mantle-bloom-*.mbworld")
# b2_upload_file takes one file up to 5 GB; saves are well below that, so no multipart path.
MAX_UPLOAD_BYTES = 5_000_000_000
# A browser may still be writing a file this recently changed.
SETTLE_SECONDS = 60
MAX_NOTE_CHARS = 400
RETRY_STATUSES = {401, 408, 429, 500, 503}
ATTEMPTS = 4
HASH_CHUNK = 1 << 20

DEFAULT_SAVES_DIR = Path.home() / "Documents" / "Mantle-Bloom Saves"
DEFAULT_DOWNLOADS_DIR = Path.home() / "Downloads"
COHORT_NAMES = ("smoke", "eval20", "heldout", "all")


def default_corpus_manifest_dir() -> Path:
    """Resolve `analysis/eval-corpus` next to the repo checkout when present, else relative CWD."""
    checkout_root = Path(__file__).resolve().parents[1]
    if (checkout_root / "analysis").is_dir():
        return checkout_root / "analysis" / "eval-corpus"
    return Path("analysis") / "eval-corpus"

CONFIG_DIR = Path.home() / ".config" / "mantle-bloom"
ENV_FILE = CONFIG_DIR / "b2.env"
PINS_FILE = CONFIG_DIR / "b2_pins.txt"
STATE_DIR = Path.home() / ".local" / "state" / "mantle-bloom"
LOCK_FILE = STATE_DIR / "b2_saves.lock"
LOG_FILE = STATE_DIR / "b2_saves.log"
HASH_CACHE = STATE_DIR / "b2_sha1_cache.json"
# Cron must not depend on a worktree that can vanish, so it runs a private copy.
INSTALLED_SCRIPT = Path.home() / ".local" / "share" / "mantle-bloom" / "b2_saves.py"
SYSTEM_PYTHON = "/usr/bin/python3"
CRON_MARKER = "# mantle-bloom-b2-saves"
# Hourly, not daily: a sleeping laptop skips cron, and a run with nothing to do is cheap.
CRON_SCHEDULE = "17 * * * *"

SEED_YEARS = re.compile(r"mantle-bloom-seed(\d+)-(\d+)y")


class B2Error(RuntimeError):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(f"B2 error {status} {code}: {message}")
        self.status = status


@dataclass(frozen=True)
class Config:
    key_id: str
    key: str
    bucket: str
    saves_dir: Path
    keep_days: float
    keep_newest: int
    downloads_dir: Path | None = None


@dataclass(frozen=True)
class Remote:
    name: str  # without REMOTE_PREFIX
    size: int
    sha1: str
    uploaded_ms: int
    info: dict[str, str] = field(default_factory=dict)
    file_id: str = ""

    @property
    def known_sha1s(self) -> set[str]:
        """Every SHA-1 this file answers to: its own, and the legacy `.mbworld` it was
        converted from (`bin/convert_saves.py` records it), so the old copy counts as held."""
        return {self.sha1} | ({self.info["legacy_sha1"]} if self.info.get("legacy_sha1") else set())


def _expand_path(raw: str, env: dict[str, str] | None = None) -> Path:
    if env and "HOME" in env:
        home = env["HOME"]
        raw = raw.replace("${HOME}", home).replace("$HOME", home)
        if raw == "~" or raw.startswith("~/"):
            raw = home + raw[1:]
    return Path(os.path.expandvars(raw)).expanduser()


def read_env_file(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    values = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            val = value.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            values[key.strip()] = val
    return values


def load_config(environ=os.environ, env_file: Path = ENV_FILE) -> Config:
    values = {**read_env_file(env_file), **environ}
    raw_saves = values.get("MANTLE_BLOOM_SAVES_DIR", "").strip()
    saves_dir = _expand_path(raw_saves, values) if raw_saves else DEFAULT_SAVES_DIR
    raw_dl = values.get("MANTLE_BLOOM_DOWNLOADS_DIR")
    if raw_dl is None:
        downloads_dir: Path | None = DEFAULT_DOWNLOADS_DIR
    elif raw_dl.strip():
        downloads_dir = _expand_path(raw_dl.strip(), values)
    else:
        downloads_dir = None
    return Config(
        key_id=values.get("B2_APPLICATION_KEY_ID", ""),
        key=values.get("B2_APPLICATION_KEY", ""),
        bucket=values.get("B2_BUCKET", ""),
        saves_dir=saves_dir,
        keep_days=float(values.get("B2_SAVES_KEEP_DAYS") or 14),
        keep_newest=int(values.get("B2_SAVES_KEEP_NEWEST") or 5),
        downloads_dir=downloads_dir,
    )


def missing_settings(cfg: Config) -> list[str]:
    settings = {
        "B2_APPLICATION_KEY_ID": cfg.key_id,
        "B2_APPLICATION_KEY": cfg.key,
        "B2_BUCKET": cfg.bucket,
    }
    return [name for name, value in settings.items() if not value]


def sha1_of(path: Path) -> str:
    digest = hashlib.sha1()
    with path.open("rb") as handle:
        while chunk := handle.read(HASH_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def load_hashes(path: Path = HASH_CACHE) -> dict:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}  # only a cache: a lost one costs one rehash


def _write_text_atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".part")
    try:
        partial.write_text(content, encoding="utf-8")
        os.replace(partial, path)
    finally:
        partial.unlink(missing_ok=True)


def save_hashes(hashes: dict, path: Path = HASH_CACHE) -> None:
    _write_text_atomic(path, json.dumps(hashes))


def _save_hashes_best_effort(hashes: dict, path: Path = HASH_CACHE) -> None:
    try:
        save_hashes(hashes, path)
    except OSError:
        pass


def cached_sha1(path: Path, hashes: dict, root: Path | None = None) -> str:
    """A save's SHA-1, rehashed only when its size or mtime moves, so hourly runs stay cheap.

    Keys by path relative to `root` when provided so subdirectory saves never collide.
    Only sync and list use this. Purge always rehashes, since it's about to delete the file.
    """
    stat = path.stat()
    stamp = [stat.st_size, stat.st_mtime_ns]
    key = path.name
    if root is not None:
        try:
            key = str(path.resolve().relative_to(root.resolve()))
        except ValueError:
            key = path.name
    entry = hashes.get(key)
    if entry and entry[:2] == stamp:
        return entry[2]
    sha1 = sha1_of(path)
    hashes[key] = [*stamp, sha1]
    return sha1


def remote_key(name: str) -> str:
    return REMOTE_PREFIX + name


def to_remote(entry: dict) -> Remote:
    info = {k: urllib.parse.unquote(v) for k, v in (entry.get("fileInfo") or {}).items()}
    return Remote(
        name=entry["fileName"].removeprefix(REMOTE_PREFIX),
        size=entry["contentLength"],
        sha1=entry["contentSha1"],
        uploaded_ms=entry["uploadTimestamp"],
        info=info,
        file_id=entry.get("fileId", ""),
    )


class B2:
    """The few B2 native API calls this tool needs."""

    def __init__(self, key_id: str, key: str, bucket: str, api_url: str = API_URL):
        self.key_id, self.key, self.bucket = key_id, key, bucket
        self.api_url = api_url
        self.token = self.account_id = self.storage_url = self.download_url = None
        self.bucket_id = self.bucket_type = None
        self.capabilities: set[str] = set()

    @staticmethod
    def _open(request: urllib.request.Request) -> bytes:
        try:
            with urllib.request.urlopen(request, timeout=600) as response:
                return response.read()
        except urllib.error.HTTPError as err:
            try:
                body = json.loads(err.read())
            except ValueError:
                body = {}
            raise B2Error(err.code, body.get("code", "unknown"), body.get("message", "")) from None

    def _authorize(self) -> None:
        basic = base64.b64encode(f"{self.key_id}:{self.key}".encode()).decode()
        request = urllib.request.Request(
            f"{self.api_url}/{API_VERSION}/b2_authorize_account",
            headers={"Authorization": f"Basic {basic}"},
        )
        auth = json.loads(self._open(request))
        storage = auth["apiInfo"]["storageApi"]
        self.token = auth["authorizationToken"]
        self.account_id = auth["accountId"]
        self.storage_url = storage["apiUrl"]
        self.download_url = storage["downloadUrl"]
        allowed = auth.get("allowed") or {}
        self.capabilities = set(allowed.get("capabilities") or storage.get("capabilities") or ())

    def _require_private(self) -> None:
        """Refuse a public bucket on every read and write, not just in doctor (#708): the
        bucket can be made public after setup, and cron would keep uploading to it."""
        self._ensure_bucket()
        if self.bucket_type != "allPrivate":
            raise B2Error(403, "bucket_not_private", f"{self.bucket} is {self.bucket_type}")

    def _ensure_bucket(self) -> None:
        if self.bucket_id:
            return
        # bucketName is required for a bucket-restricted key and harmless for any other.
        found = self._call(
            "b2_list_buckets",
            {"accountId": self._account(), "bucketName": self.bucket},
        )["buckets"]
        if not found:
            raise B2Error(404, "no_such_bucket", f"bucket {self.bucket!r} not found")
        self.bucket_id = found[0]["bucketId"]
        self.bucket_type = found[0]["bucketType"]

    def _account(self) -> str:
        if not self.token:
            self._authorize()
        return self.account_id

    def _call(self, endpoint: str, payload: dict) -> dict:
        self._account()
        for attempt in range(ATTEMPTS):
            request = urllib.request.Request(
                f"{self.storage_url}/{API_VERSION}/{endpoint}",
                data=json.dumps(payload).encode(),
                headers={"Authorization": self.token},
            )
            try:
                return json.loads(self._open(request))
            except B2Error as err:
                if err.status not in RETRY_STATUSES or attempt == ATTEMPTS - 1:
                    raise
                if err.status == 401:
                    self._authorize()  # tokens last a day
                else:
                    time.sleep(2**attempt)
        raise AssertionError("unreachable")

    def type_of_bucket(self) -> str:
        self._ensure_bucket()
        return self.bucket_type

    def list_files(self) -> list[Remote]:
        self._require_private()
        files, start = [], None
        while True:
            query = {"bucketId": self.bucket_id, "prefix": REMOTE_PREFIX, "maxFileCount": 1000}
            if start:
                query["startFileName"] = start
            page = self._call("b2_list_file_names", query)
            files += [
                to_remote(entry)
                for entry in page["files"]
                if entry.get("action", "upload") == "upload"
            ]
            start = page.get("nextFileName")
            if not start:
                return files

    def upload(self, path: Path, name: str, sha1: str, info: dict[str, str]) -> Remote:
        self._require_private()
        size = path.stat().st_size
        for attempt in range(ATTEMPTS):
            target = self._call("b2_get_upload_url", {"bucketId": self.bucket_id})
            headers = {
                "Authorization": target["authorizationToken"],
                "X-Bz-File-Name": urllib.parse.quote(remote_key(name), safe="/"),
                "Content-Type": "application/octet-stream",
                "Content-Length": str(size),  # B2 refuses chunked uploads
                "X-Bz-Content-Sha1": sha1,
            }
            for key, value in info.items():
                headers[f"X-Bz-Info-{key}"] = urllib.parse.quote(value, safe="")
            try:
                with path.open("rb") as body:
                    request = urllib.request.Request(target["uploadUrl"], body, headers)
                    return to_remote(json.loads(self._open(request)))
            except (B2Error, OSError) as err:
                retriable = not isinstance(err, B2Error) or err.status in RETRY_STATUSES
                if not retriable or attempt == ATTEMPTS - 1:
                    raise
                time.sleep(2**attempt)
        raise AssertionError("unreachable")

    def copy(self, source: Remote, name: str, info: dict[str, str]) -> Remote:
        """Server-side copy under a new name with new file info: no bytes cross this machine."""
        self._require_private()
        entry = self._call(
            "b2_copy_file",
            {
                "sourceFileId": source.file_id,
                "fileName": remote_key(name),
                "metadataDirective": "REPLACE",
                "contentType": "application/octet-stream",
                "fileInfo": {key: urllib.parse.quote(value, safe="") for key, value in info.items()},
            },
        )
        return to_remote(entry)

    def download(self, name: str, dest: Path) -> str:
        """Stream a file to `dest` and return the SHA-1 of what arrived."""
        self._account()
        url = "/".join(
            [
                self.download_url,
                "file",
                urllib.parse.quote(self.bucket, safe=""),
                urllib.parse.quote(remote_key(name), safe="/"),
            ]
        )
        request = urllib.request.Request(url, headers={"Authorization": self.token})
        digest = hashlib.sha1()
        try:
            with urllib.request.urlopen(request, timeout=600) as response, dest.open("wb") as out:
                while chunk := response.read(HASH_CHUNK):
                    digest.update(chunk)
                    out.write(chunk)
        except urllib.error.HTTPError as err:
            raise B2Error(err.code, "download_failed", name) from None
        return digest.hexdigest()

    def delete(self, name: str) -> int:
        """Delete every version of a file and return how many went."""
        self._ensure_bucket()  # not private-only: this is how to clean up a public bucket
        key = remote_key(name)
        doomed = []
        query = {
            "bucketId": self.bucket_id,
            "prefix": key,
            "startFileName": key,
            "maxFileCount": 1000,
        }
        while True:
            page = self._call("b2_list_file_versions", query)
            doomed += [version for version in page["files"] if version["fileName"] == key]
            # Names sort together, so the first page past this name means all its versions are in.
            if page.get("nextFileName") != key:
                break
            query["startFileId"] = page["nextFileId"]
        for version in doomed:
            self._call(
                "b2_delete_file_version",
                {"fileName": key, "fileId": version["fileId"]},
            )
        return len(doomed)


def save_metadata(path: Path, note: str = "", machine: str | None = None) -> dict[str, str]:
    """What the bucket records about a save, read from its name and zip manifest."""
    stat = path.stat()
    info = {
        "src_last_modified_millis": str(int(stat.st_mtime * 1000)),
        "machine": machine or socket.gethostname(),
        "kind": path.suffix.lstrip(".") or "file",
    }
    if match := SEED_YEARS.search(path.name):
        info["seed"], info["sim_years"] = match.groups()
    try:
        with zipfile.ZipFile(path) as archive:
            manifest = json.loads(archive.read("manifest.json"))
        info["format_version"] = str(manifest.get("version", ""))
        info["world_name"] = str(manifest.get("name", ""))
    except (zipfile.BadZipFile, KeyError, ValueError):
        pass  # pickled saves before format 5, and files that aren't saves
    if note:
        info["note"] = note[:MAX_NOTE_CHARS]
    return {key: value for key, value in info.items() if value}


def local_saves(saves_dir: Path) -> list[Path]:
    # listdir, not glob: glob hides a PermissionError, so cron blocked from ~/Downloads by
    # macOS privacy controls would see no saves and report success forever.
    try:
        names = os.listdir(saves_dir)
    except FileNotFoundError:
        return []
    return sorted(
        saves_dir / name
        for name in names
        if any(fnmatch.fnmatchcase(name, pattern) for pattern in SAVE_PATTERNS)
    )


def read_pins(path: Path = PINS_FILE) -> set[str]:
    return set(path.read_text().split("\n")) - {""} if path.exists() else set()


def write_pins(pins: set[str], path: Path = PINS_FILE) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(f"{name}\n" for name in sorted(pins)))


def unique_remote_name(name: str, sha1: str, taken: set[str]) -> str:
    """Keep two different saves that share a name from becoming versions of one file."""
    if name not in taken:
        return name
    path = Path(name)
    return f"{path.stem}-{sha1[:8]}{path.suffix}"


def push_file(client, path: Path, remotes: list[Remote], note: str = "") -> Remote:
    size = path.stat().st_size
    if size > MAX_UPLOAD_BYTES:
        raise ValueError(f"{path.name} is {size} bytes, over the {MAX_UPLOAD_BYTES} upload limit")
    sha1 = sha1_of(path)
    if existing := next((r for r in remotes if sha1 in r.known_sha1s), None):
        print(f"already in bucket: {path.name} as {existing.name}")
        return existing
    name = unique_remote_name(path.name, sha1, {r.name for r in remotes})
    remote = client.upload(path, name, sha1, save_metadata(path, note))
    if remote.sha1 != sha1:
        raise ValueError(f"{path.name}: bucket reports SHA-1 {remote.sha1}, expected {sha1}")
    remotes.append(remote)
    print(f"pushed {path.name} as {name} ({size / 1e6:.0f} MB)")
    return remote


def _files_identical(a: Path, b: Path) -> bool:
    return a.stat().st_size == b.stat().st_size and sha1_of(a) == sha1_of(b)


def adopt_downloads(downloads_dir: Path, saves_dir: Path, now: float) -> list[Path]:
    """Move settled browser-downloaded saves from `downloads_dir` into `saves_dir`."""
    if not downloads_dir.exists() or downloads_dir.resolve() == saves_dir.resolve():
        return []
    moved: list[Path] = []
    for path in local_saves(downloads_dir):
        if now - path.stat().st_mtime < SETTLE_SECONDS:
            continue
        dest = saves_dir / path.name
        if dest.exists():
            if _files_identical(dest, path):
                path.unlink()
            else:
                print(
                    f"skipping download {path.name}: {dest} exists with different contents",
                    file=sys.stderr,
                )
            continue
        saves_dir.mkdir(parents=True, exist_ok=True)
        os.replace(path, dest)
        moved.append(dest)
    return moved


def migrate_saves(src: Path, dest: Path, *, dry_run: bool = False) -> list[Path]:
    """Move saves plus `LEGACY_HASHES.json` / mantle-bloom `SHA256SUMS` from `src` to `dest`."""
    if not src.exists() or src.resolve() == dest.resolve():
        return []
    candidates = local_saves(src)
    legacy_hashes = src / "LEGACY_HASHES.json"
    if legacy_hashes.is_file():
        candidates.append(legacy_hashes)
    sums = src / "SHA256SUMS"
    if sums.is_file() and "mantle-bloom-" in sums.read_text(encoding="utf-8", errors="ignore"):
        candidates.append(sums)
    moved: list[Path] = []
    for path in candidates:
        target = dest / path.name
        if target.exists():
            if not _files_identical(target, path):
                print(f"skipping {path.name}: {target} exists with different contents", file=sys.stderr)
            continue
        print(f"{'would move' if dry_run else 'moved'} {path} -> {target}")
        if not dry_run:
            dest.mkdir(parents=True, exist_ok=True)
            os.replace(path, target)
        moved.append(target)
    return moved


def sync(client, saves_dir: Path, now: float, hashes: dict | None = None) -> int:
    """Push every settled local save the bucket lacks; returns how many failed.

    Compares contents: a save re-written under one name, even at one size, is a new save.
    """
    hashes = {} if hashes is None else hashes
    remotes = client.list_files()
    failures = 0
    for path in local_saves(saves_dir):
        if now - path.stat().st_mtime < SETTLE_SECONDS:
            continue
        try:
            if cached_sha1(path, hashes, root=saves_dir) not in {
                s for remote in remotes for s in remote.known_sha1s
            }:
                push_file(client, path, remotes)
        except (B2Error, OSError, ValueError) as err:
            failures += 1
            print(f"FAILED {path.name}: {err}", file=sys.stderr)
    return failures


def purge_candidates(
    paths: list[Path], pins: set[str], now: float, keep_days: float, keep_newest: int
) -> list[Path]:
    """Saves old enough to purge, before checking the bucket holds them."""
    newest_first = sorted(paths, key=lambda path: path.stat().st_mtime, reverse=True)
    cutoff = now - keep_days * 86400
    return [
        path
        for path in newest_first[keep_newest:]
        if path.stat().st_mtime < cutoff and path.name not in pins
    ]


def purge(client, cfg: Config, now: float, dry_run: bool, pins: set[str]) -> list[Path]:
    """Delete old local saves, each only if a fresh listing shows the same bytes in the bucket."""
    candidates = purge_candidates(
        local_saves(cfg.saves_dir), pins, now, cfg.keep_days, cfg.keep_newest
    )
    if not candidates:
        return []
    in_bucket = {s for remote in client.list_files() for s in remote.known_sha1s}
    purged = []
    for path in candidates:
        if sha1_of(path) not in in_bucket:
            print(f"keeping {path.name}: not in bucket")
            continue
        print(f"{'would purge' if dry_run else 'purged'} {path.name}")
        if not dry_run:
            path.unlink()
        purged.append(path)
    return purged


def resolve_remote(remotes: list[Remote], query: str, *, quiet: bool = False) -> Remote:
    """The bucket file a name or a full SHA-1 refers to: an exact name first, then the
    `.mbworld` name or SHA-1 a file was converted from (`bin/convert_saves.py`)."""
    stream = sys.stderr if quiet else sys.stdout
    for match in (
        lambda r: r.name == query,
        lambda r: r.info.get("legacy_name") == query,
        lambda r: r.sha1 == query,
        lambda r: r.info.get("legacy_sha1") == query,
    ):
        found = [r for r in remotes if match(r)]
        if len(found) == 1:
            if found[0].name != query:
                print(f"{query} is {found[0].name}", file=stream)
            return found[0]
        if found:
            raise ValueError(f"{query} matches several files: {', '.join(r.name for r in found)}")
    raise ValueError(f"{query} is not in the bucket")


def pull(
    client,
    name: str,
    saves_dir: Path,
    *,
    quiet: bool = False,
    dest_name: str = "",
) -> Path:
    stream = sys.stderr if quiet else sys.stdout
    remote = resolve_remote(client.list_files(), name, quiet=quiet)
    remote_name = remote.name
    target_name = Path(dest_name).name if dest_name else Path(remote_name).name
    dest = saves_dir / target_name  # a bucket name must not escape the saves directory
    if dest.exists():
        if sha1_of(dest) == remote.sha1:
            print(f"already here: {dest}", file=stream)
            return dest
        raise ValueError(f"{dest} exists with different contents; move it first")
    saves_dir.mkdir(parents=True, exist_ok=True)
    partial = dest.with_name(dest.name + ".part")
    try:
        sha1 = client.download(remote_name, partial)
        if sha1 != remote.sha1:
            raise ValueError(f"{remote_name}: downloaded SHA-1 {sha1}, expected {remote.sha1}")
        os.replace(partial, dest)
    finally:
        partial.unlink(missing_ok=True)
    print(f"pulled {dest}", file=stream)
    return dest


def load_corpus_manifest(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if "worlds" not in data or "corpus_id" not in data:
        raise ValueError(f"{path} is not a valid eval-corpus manifest")
    return data


def _version_sort_key(path: Path) -> tuple[tuple[int, int | str], ...]:
    return tuple(
        (0, int(part)) if part.isdigit() else (1, part)
        for part in re.split(r"(\d+)", path.stem)
        if part
    )


def latest_corpus_manifest(manifest_dir: Path | None = None) -> Path | None:
    target = default_corpus_manifest_dir() if manifest_dir is None else manifest_dir
    if not target.is_dir():
        return None
    manifests = sorted(target.glob("*.json"), key=_version_sort_key)
    return manifests[-1] if manifests else None


def manifest_protection(manifest_dir: Path | None = None) -> tuple[list[Path], set[str]]:
    target = default_corpus_manifest_dir() if manifest_dir is None else manifest_dir
    if not target.is_dir():
        return [], set()
    loaded: list[Path] = []
    sha1s: set[str] = set()
    for path in sorted(target.glob("*.json"), key=_version_sort_key):
        try:
            data = load_corpus_manifest(path)
        except (OSError, ValueError):
            continue
        loaded.append(path)
        for world in data.get("worlds", []):
            if sha1 := world.get("sha1"):
                sha1s.add(str(sha1))
    return loaded, sha1s


def all_manifest_sha1s(manifest_dir: Path | None = None) -> set[str]:
    return manifest_protection(manifest_dir)[1]


def _entry_matches_cohort(entry: dict, cohort: str) -> bool:
    if cohort == "all":
        return True
    return cohort in entry.get("cohorts", [])


def _corpus_entry_dest(saves_dir: Path, corpus_id: str, entry: dict) -> Path:
    return saves_dir / "corpus" / corpus_id / Path(entry["filename"]).name


def _is_save_file(path: Path) -> bool:
    if not path.is_file() or path.name.endswith((".part", ".ckpt.bloom")):
        return False
    return any(fnmatch.fnmatchcase(path.name, pattern) for pattern in SAVE_PATTERNS)


def _entry_is_local(dest: Path, expected_sha1: str, hashes: dict, saves_dir: Path) -> bool:
    if not dest.is_file():
        return False
    if not expected_sha1:
        return True
    return cached_sha1(dest, hashes, root=saves_dir) == expected_sha1


def pull_cohort(
    client,
    cfg: Config,
    cohort: str,
    manifest_path: Path,
    *,
    quiet: bool = True,
    hashes: dict | None = None,
) -> list[Path]:
    if cohort not in COHORT_NAMES:
        raise ValueError(f"Unknown cohort {cohort!r}; expected one of {COHORT_NAMES}")
    manifest = load_corpus_manifest(manifest_path)
    corpus_id = str(manifest["corpus_id"])
    corpus_dir = cfg.saves_dir / "corpus" / corpus_id
    selected = [e for e in manifest["worlds"] if _entry_matches_cohort(e, cohort)]
    if not selected:
        raise ValueError(f"Cohort {cohort!r} matched 0 worlds in {manifest_path}")
    own_hashes = hashes is None
    active_hashes = load_hashes() if hashes is None else hashes
    resolved: list[Path] = []
    for entry in selected:
        dest = _corpus_entry_dest(cfg.saves_dir, corpus_id, entry)
        expected_sha1 = str(entry.get("sha1", ""))
        if expected_sha1 and _entry_is_local(dest, expected_sha1, active_hashes, cfg.saves_dir):
            resolved.append(dest)
            continue
        query = expected_sha1 or str(entry.get("bucket_name") or entry["filename"])
        pulled = pull(client, query, corpus_dir, quiet=quiet, dest_name=entry["filename"])
        cached_sha1(pulled, active_hashes, root=cfg.saves_dir)
        resolved.append(pulled)
    if own_hashes:
        _save_hashes_best_effort(active_hashes)
    return resolved


def _find_local_save(saves_dir: Path, query: str, hashes: dict | None = None) -> Path | None:
    own_hashes = hashes is None
    active_hashes = load_hashes() if hashes is None else hashes
    try:
        direct = saves_dir / Path(query).name
        if direct.is_file() and not direct.name.endswith((".part", ".ckpt.bloom")):
            if direct.name == query:
                return direct
            if len(query) == 40 and _is_save_file(direct) and cached_sha1(direct, active_hashes, root=saves_dir) == query:
                return direct
        corpus_root = saves_dir / "corpus"
        if corpus_root.is_dir():
            for candidate in sorted(corpus_root.rglob("*")):
                if not _is_save_file(candidate):
                    continue
                if candidate.name == query or (
                    len(query) == 40 and cached_sha1(candidate, active_hashes, root=saves_dir) == query
                ):
                    return candidate
        return None
    finally:
        if own_hashes:
            _save_hashes_best_effort(active_hashes)


def resolve_save(
    client_fn,
    cfg: Config,
    query: str,
    manifest_path: Path | None = None,
    *,
    hashes: dict | None = None,
) -> list[Path]:
    own_hashes = hashes is None
    active_hashes = load_hashes() if hashes is None else hashes
    try:
        if query in COHORT_NAMES:
            chosen = manifest_path or latest_corpus_manifest()
            if chosen is None:
                raise ValueError(f"No corpus manifest found in {default_corpus_manifest_dir()}")
            manifest = load_corpus_manifest(chosen)
            selected = [e for e in manifest["worlds"] if _entry_matches_cohort(e, query)]
            corpus_id = str(manifest["corpus_id"])
            all_local = bool(selected) and all(
                _entry_is_local(
                    _corpus_entry_dest(cfg.saves_dir, corpus_id, e),
                    str(e.get("sha1", "")),
                    active_hashes,
                    cfg.saves_dir,
                )
                for e in selected
            )
            if all_local:
                return [_corpus_entry_dest(cfg.saves_dir, corpus_id, e) for e in selected]
            return pull_cohort(client_fn(), cfg, query, chosen, quiet=True, hashes=active_hashes)
        if local := _find_local_save(cfg.saves_dir, query, hashes=active_hashes):
            return [local]
        return [pull(client_fn(), query, cfg.saves_dir, quiet=True)]
    finally:
        if own_hashes:
            _save_hashes_best_effort(active_hashes)


def push_corpus(client, cfg: Config, manifest_path: Path, *, cohort: str = "all") -> int:
    manifest = load_corpus_manifest(manifest_path)
    corpus_id = str(manifest["corpus_id"])
    remotes = client.list_files()
    selected = [e for e in manifest["worlds"] if _entry_matches_cohort(e, cohort)]
    if not selected:
        raise ValueError(f"Cohort {cohort!r} matched 0 worlds in {manifest_path}")
    uploaded = 0
    skipped = 0
    for entry in selected:
        local_path = _corpus_entry_dest(cfg.saves_dir, corpus_id, entry)
        if not local_path.is_file():
            skipped += 1
            continue
        note = f"corpus:{corpus_id} {entry.get('age_bucket', '')} d{entry.get('node_density', '')}".strip()
        remote = push_file(client, local_path, remotes, note=note)
        entry["bucket_name"] = remote.name
        entry["sha1"] = remote.sha1
        uploaded += 1
    if skipped:
        print(f"skipped {skipped} unbuilt corpus save(s) not present under {cfg.saves_dir / 'corpus' / corpus_id}")
    _write_text_atomic(manifest_path, json.dumps(manifest, indent=2) + "\n")
    return uploaded


def _lesson_objects() -> set[str]:
    # Cron sync and local purge still work from the standalone copy. Remote deletion
    # requires the checkout so missing evidence cannot unprotect a rollback (#1448).
    sys.path.insert(0, str(Path(__file__).resolve().parent / "debug"))
    import lesson_earth_inputs

    _, versions = lesson_earth_inputs.registry()
    return {entry[kind]["object"] for entry in versions.values() for kind in ("raw", "settled")}


def prune_remote_candidates(
    remotes: list[Remote],
    protected_sha1s: set[str],
    now: float,
    older_than_days: float,
) -> list[Remote]:
    retained = _lesson_objects()
    cutoff_ms = (now - older_than_days * 86400.0) * 1000.0
    return [
        remote
        for remote in remotes
        if remote.name not in retained
        and remote.uploaded_ms < cutoff_ms
        and not (remote.known_sha1s & protected_sha1s)
        and not str(remote.info.get("note", "")).strip()
    ]


def prune_remote(
    client,
    protected_sha1s: set[str],
    now: float,
    older_than_days: float,
    *,
    dry_run: bool = True,
) -> list[Remote]:
    candidates = prune_remote_candidates(
        client.list_files(), protected_sha1s, now, older_than_days
    )
    for remote in candidates:
        age_days = (now - remote.uploaded_ms / 1000.0) / 86400.0
        print(f"{'would delete' if dry_run else 'deleting'} {remote.name} ({age_days:.1f}d old)")
        if not dry_run:
            client.delete(remote.name)
    return candidates


def catalog(remotes: list[Remote], local: dict[str, tuple], pins: set[str]) -> list[dict]:
    """One row per file, joining the bucket's metadata with what this machine holds.

    `local` maps name to (size, SHA-1). `both` means the same bytes are in both places.
    """
    local_sha1s = {sha1 for _size, sha1 in local.values()}
    rows = []
    for remote in remotes:
        rows.append(
            {
                "name": remote.name,
                "where": "both" if remote.known_sha1s & local_sha1s else "cloud",
                "size": remote.size,
                "sha1": remote.sha1,
                "uploaded": datetime.fromtimestamp(
                    remote.uploaded_ms / 1000, timezone.utc
                ).isoformat(timespec="seconds"),
                "pinned": bool(pins & {remote.name, remote.info.get("legacy_name")}),
                **remote.info,
            }
        )
    remote_sha1s = {s for remote in remotes for s in remote.known_sha1s}
    for name, (size, sha1) in sorted(local.items()):
        if sha1 not in remote_sha1s:
            rows.append(
                {"name": name, "where": "local", "size": size, "sha1": sha1, "pinned": name in pins}
            )
    return sorted(rows, key=lambda row: (row.get("uploaded", ""), row["name"]))


def print_catalog(rows: list[dict]) -> None:
    for row in rows:
        myr = f"{int(row['sim_years']) / 1e6:.1f} Myr" if "sim_years" in row else "-"
        parts = [
            f"{row['where']:5}{'*' if row['pinned'] else ' '}",
            f"{row['size'] / 1e6:6.0f} MB",
            f"{myr:>12}",
            f"{row.get('uploaded', '-')[:10]:10}",
            f"{row.get('machine', '-'):20}",
            row["name"],
        ]
        extra = " | ".join(row[key] for key in ("world_name", "note") if key in row)
        print("  ".join(parts) + (f"  [{extra}]" if extra else ""))
    print(f"{len(rows)} files; * is pinned on this machine")


def client_for(cfg: Config) -> B2:
    if missing := missing_settings(cfg):
        sys.exit(f"Set {', '.join(missing)} in {ENV_FILE}; see the b2-saves skill.")
    return B2(cfg.key_id, cfg.key, cfg.bucket)


def read_crontab() -> str:
    result = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
    return result.stdout if result.returncode == 0 else ""  # "no crontab" exits non-zero


def write_crontab(text: str) -> None:
    subprocess.run(["crontab", "-"], input=text, text=True, check=True)


def without_cron_line(crontab: str) -> str:
    return "".join(
        line + "\n" for line in crontab.splitlines() if not line.endswith(CRON_MARKER)
    )


def stable_python() -> str:
    """An interpreter that outlives this shell: a venv can vanish, and so can Homebrew's
    versioned path after an upgrade, and either would silently stop the cron job."""
    try:
        subprocess.run([SYSTEM_PYTHON, "--version"], capture_output=True, check=True)
        return SYSTEM_PYTHON
    except (OSError, subprocess.CalledProcessError):
        return getattr(sys, "_base_executable", None) or sys.executable


def cron_line(python: str, script: Path, log: Path) -> str:
    return f'{CRON_SCHEDULE} "{python}" "{script}" cron >> "{log}" 2>&1 {CRON_MARKER}\n'


def env_file_is_private(path: Path = ENV_FILE) -> bool:
    return not path.exists() or path.stat().st_mode & 0o077 == 0


def run_sync(client, cfg: Config, now: float) -> int:
    if cfg.downloads_dir is not None:
        try:
            adopt_downloads(cfg.downloads_dir, cfg.saves_dir, now)
        except PermissionError as err:
            print(f"WARNING: cannot adopt downloads from {cfg.downloads_dir}: {err}", file=sys.stderr)
    hashes = load_hashes()
    try:
        return sync(client, cfg.saves_dir, now, hashes)
    finally:
        save_hashes(hashes)


def _check_dir_writable(path: Path) -> str | None:
    try:
        path.mkdir(parents=True, exist_ok=True)
        os.listdir(path)
        probe = path / f".b2_doctor_{os.getpid()}.tmp"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return None
    except OSError as err:
        return str(err)


def _icloud_warnings(saves_dir: Path) -> list[str]:
    warnings: list[str] = []
    icloud_docs = Path.home() / "Library" / "Mobile Documents" / "com~apple~CloudDocs" / "Documents"
    docs_dir = Path.home() / "Documents"
    try:
        in_docs = saves_dir.resolve() == docs_dir.resolve() or docs_dir.resolve() in saves_dir.resolve().parents
    except OSError:
        in_docs = False
    if in_docs and icloud_docs.exists():
        warnings.append(
            "WARNING: iCloud Desktop & Documents appears active; multi-GB saves under "
            f"{saves_dir} may sync or be evicted by Optimize Mac Storage"
        )
    if saves_dir.is_dir() and any(saves_dir.glob("*.icloud")):
        warnings.append(f"WARNING: .icloud placeholder files found in {saves_dir}")
    return warnings


def cmd_doctor(cfg: Config, _args: argparse.Namespace) -> int:
    print(f"saves directory: {cfg.saves_dir}")
    print(f"policy: keep {cfg.keep_newest} newest and anything under {cfg.keep_days:g} days")
    print(f"cron: {'installed' if CRON_MARKER in read_crontab() else 'not installed'}")
    healthy = True
    corpus_dir = cfg.saves_dir / "corpus"
    check_dirs = (cfg.saves_dir, corpus_dir) if corpus_dir.exists() else (cfg.saves_dir,)
    for target in check_dirs:
        if err := _check_dir_writable(target):
            print(f"WARNING: cannot access/write {target}: {err}")
            healthy = False
    for warning in _icloud_warnings(cfg.saves_dir):
        print(warning)
    if missing := missing_settings(cfg):
        print(f"missing in {ENV_FILE}: {', '.join(missing)}")
        return 1
    if not env_file_is_private():
        print(f"WARNING: {ENV_FILE} is readable by other users; run chmod 600 on it")
        healthy = False
    client = client_for(cfg)
    bucket_type = client.type_of_bucket()
    if bucket_type != "allPrivate":
        print(f"WARNING: bucket {cfg.bucket} is {bucket_type}, so anyone could download saves")
        return 1
    files = client.list_files()
    caps = getattr(client, "capabilities", set())
    del_status = "yes" if "deleteFiles" in caps else ("no" if caps else "unknown")
    print(f"bucket {cfg.bucket}: {bucket_type}, {len(files)} files (deleteFiles={del_status})")
    return 0 if healthy else 1


def cmd_list(cfg: Config, args: argparse.Namespace) -> int:
    hashes = load_hashes()
    local = {
        path.name: (path.stat().st_size, cached_sha1(path, hashes, root=cfg.saves_dir))
        for path in local_saves(cfg.saves_dir)
    }
    save_hashes(hashes)
    rows = catalog(client_for(cfg).list_files(), local, read_pins())
    if args.json:
        print(json.dumps(rows, indent=2))
    else:
        print_catalog(rows)
    return 0


def cmd_push(cfg: Config, args: argparse.Namespace) -> int:
    client = client_for(cfg)
    remotes = client.list_files()
    for file in args.files:
        push_file(client, Path(file), remotes, args.note)
    return 0


def cmd_pull(cfg: Config, args: argparse.Namespace) -> int:
    client = client_for(cfg)
    dest = _expand_path(str(args.dest)) if args.dest else cfg.saves_dir
    for name in args.names:
        pull(client, name, dest)
    return 0


def cmd_resolve(cfg: Config, args: argparse.Namespace) -> int:
    manifest = Path(args.manifest) if args.manifest else None
    paths = resolve_save(lambda: client_for(cfg), cfg, args.query, manifest_path=manifest)
    for path in paths:
        print(path)
    return 0


def cmd_pull_cohort(cfg: Config, args: argparse.Namespace) -> int:
    manifest = Path(args.manifest) if args.manifest else latest_corpus_manifest()
    if manifest is None:
        sys.exit(f"No corpus manifest found in {default_corpus_manifest_dir()}")
    paths = pull_cohort(client_for(cfg), cfg, args.cohort, manifest, quiet=True)
    for path in paths:
        print(path)
    return 0


def cmd_push_corpus(cfg: Config, args: argparse.Namespace) -> int:
    count = push_corpus(client_for(cfg), cfg, Path(args.manifest), cohort=args.cohort)
    print(f"synced {count} corpus save(s) and updated {args.manifest}")
    return 0


def cmd_prune_remote(cfg: Config, args: argparse.Namespace) -> int:
    manifest_dir = Path(args.manifest_dir) if args.manifest_dir else default_corpus_manifest_dir()
    manifests, protected = manifest_protection(manifest_dir)
    if args.yes and not manifests and not args.allow_no_manifests:
        sys.exit(
            f"Refusing prune-remote --yes: 0 corpus manifests loaded from {manifest_dir} "
            "(pass --allow-no-manifests to override)."
        )
    pruned = prune_remote(
        client_for(cfg),
        protected,
        time.time(),
        args.older_than_days,
        dry_run=not args.yes,
    )
    verb = "deleted" if args.yes else "would delete"
    print(f"{len(pruned)} remote save(s) {verb} ({len(protected)} manifest SHA-1s protected)")
    return 0


def cmd_migrate(cfg: Config, args: argparse.Namespace) -> int:
    src = _expand_path(args.src)
    moved = migrate_saves(src, cfg.saves_dir, dry_run=args.dry_run)
    print(f"{len(moved)} file(s) {'would be ' if args.dry_run else ''}moved to {cfg.saves_dir}")
    return 0


def cmd_sync(cfg: Config, _args: argparse.Namespace) -> int:
    return 1 if run_sync(client_for(cfg), cfg, time.time()) else 0


def cmd_purge(cfg: Config, args: argparse.Namespace) -> int:
    purged = purge(client_for(cfg), cfg, time.time(), args.dry_run, read_pins())
    print(f"{len(purged)} saves {'would be ' if args.dry_run else ''}purged")
    return 0


def cmd_pin(_cfg: Config, args: argparse.Namespace) -> int:
    write_pins(read_pins() | {args.name})
    return 0


def cmd_unpin(_cfg: Config, args: argparse.Namespace) -> int:
    write_pins(read_pins() - {args.name})
    return 0


def cmd_delete_remote(cfg: Config, args: argparse.Namespace) -> int:
    if not args.yes:
        sys.exit("Deleting from the bucket can't be undone; pass --yes to confirm.")
    if args.name in _lesson_objects():
        sys.exit("Remove the reviewed lesson version before deleting its input")
    print(f"deleted {client_for(cfg).delete(args.name)} versions of {args.name}")
    return 0


def cmd_cron(cfg: Config, _args: argparse.Namespace) -> int:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with LOCK_FILE.open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("previous run still going")
            return 0
        print(datetime.now().isoformat(timespec="seconds"))
        client = client_for(cfg)
        now = time.time()
        # A failed push can't lose anything: purge checks the bucket for each file itself.
        failures = run_sync(client, cfg, now)
        purge(client, cfg, now, dry_run=False, pins=read_pins())
    return 1 if failures else 0


def cmd_install_cron(_cfg: Config, _args: argparse.Namespace) -> int:
    INSTALLED_SCRIPT.parent.mkdir(parents=True, exist_ok=True)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copy2(Path(__file__).resolve(), INSTALLED_SCRIPT)
    line = cron_line(stable_python(), INSTALLED_SCRIPT, LOG_FILE)
    write_crontab(without_cron_line(read_crontab()) + line)
    print(f"installed: {line.strip()}")
    return 0


def cmd_uninstall_cron(_cfg: Config, _args: argparse.Namespace) -> int:
    write_crontab(without_cron_line(read_crontab()))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name: str, handler) -> argparse.ArgumentParser:
        sub = commands.add_parser(name)
        sub.set_defaults(handler=handler)
        return sub

    add("doctor", cmd_doctor)
    add("list", cmd_list).add_argument("--json", action="store_true")
    push_parser = add("push", cmd_push)
    push_parser.add_argument("files", nargs="+")
    push_parser.add_argument("--note", default="")
    pull_parser = add("pull", cmd_pull)
    pull_parser.add_argument("names", nargs="+")
    pull_parser.add_argument("--dest", default="", help="Destination directory (default: saves_dir)")
    resolve_parser = add("resolve", cmd_resolve)
    resolve_parser.add_argument("query", help="Save filename, SHA-1, or cohort name")
    resolve_parser.add_argument("--manifest", default="", help="Override corpus manifest JSON path")
    cohort_parser = add("pull-cohort", cmd_pull_cohort)
    cohort_parser.add_argument("cohort", choices=COHORT_NAMES)
    cohort_parser.add_argument("--manifest", default="", help="Corpus manifest JSON path")
    push_corpus_parser = add("push-corpus", cmd_push_corpus)
    push_corpus_parser.add_argument("manifest")
    push_corpus_parser.add_argument("--cohort", choices=COHORT_NAMES, default="all")
    prune_parser = add("prune-remote", cmd_prune_remote)
    prune_parser.add_argument("--older-than-days", type=float, required=True)
    prune_parser.add_argument("--manifest-dir", default=None)
    prune_parser.add_argument("--yes", action="store_true")
    prune_parser.add_argument("--allow-no-manifests", action="store_true")
    migrate_parser = add("migrate", cmd_migrate)
    migrate_parser.add_argument("--from", dest="src", default=str(DEFAULT_DOWNLOADS_DIR))
    migrate_parser.add_argument("--dry-run", action="store_true")
    add("sync", cmd_sync)
    add("purge", cmd_purge).add_argument("--dry-run", action="store_true")
    add("pin", cmd_pin).add_argument("name")
    add("unpin", cmd_unpin).add_argument("name")
    delete_parser = add("delete-remote", cmd_delete_remote)
    delete_parser.add_argument("name")
    delete_parser.add_argument("--yes", action="store_true")
    add("cron", cmd_cron)
    add("install-cron", cmd_install_cron)
    add("uninstall-cron", cmd_uninstall_cron)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.handler(load_config(), args)
    except PermissionError as err:
        # macOS TCC privacy controls block cron/headless apps from protected folders until granted access.
        print(
            f"error: {err}; on macOS, grant Full Disk Access (or Documents access) for your saves directory",
            file=sys.stderr,
        )
    except (B2Error, ValueError, OSError) as err:
        print(f"error: {err}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
