"""Fingerprints shared by the lessons that serve a committed, prepared dataset (#1220, #1219).

Standard library only: the hosted front process imports the loaders that use this.
"""

from __future__ import annotations

from collections.abc import Iterable
import hashlib
import json
from pathlib import Path


def manifest_files(root: Path, manifest: Iterable[str]) -> list[Path]:
    """The files under `root` that `manifest` names, sorted. Raises FileNotFoundError when an entry matches no
    file, so a renamed engine file cannot silently drop out of a fingerprint."""
    paths: set[Path] = set()
    for pattern in manifest:
        matched = [p for p in root.glob(pattern) if p.is_file() and "__pycache__" not in p.parts]
        if not matched:
            raise FileNotFoundError(f"fingerprint manifest entry matches no file: {pattern}")
        paths.update(matched)
    return sorted(paths)


def engine_input_fingerprint(root: Path, manifest: Iterable[str]) -> str:
    """SHA-256 over the manifest's files under `root`: each relative path and the hash of its text with
    line endings normalised, so a Windows checkout agrees with a Linux one."""
    digest = hashlib.sha256()
    for path in manifest_files(root, manifest):
        text = path.read_bytes().replace(b"\r\n", b"\n")
        digest.update(path.relative_to(root).as_posix().encode() + b"\0" + hashlib.sha256(text).digest())
    return digest.hexdigest()


def content_fingerprint(dataset: dict) -> str:
    """SHA-256 of a dataset's numbers and provenance: everything but the `fingerprints` block and
    the volatile preparation fields, as sorted compact JSON."""
    content = {k: v for k, v in dataset.items() if k not in ("fingerprints", "prepared")}
    return hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
