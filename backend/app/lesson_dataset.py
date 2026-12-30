"""Fingerprints shared by the lessons that serve a committed, prepared dataset (#1220, #1219).

Standard library only: the hosted front process imports the loaders that use this.
"""

from __future__ import annotations

from collections.abc import Iterable
import hashlib
import io
import json
import re
import tokenize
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


# Keep tool directives and encoding declarations, even if a comment moves into
# the first two lines. Only ordinary, standalone prose is dispensable (#1335).
_DIRECTIVE = re.compile(rb"coding[:=]|^\s*(?:type|fmt|noqa|pragma|ruff|pyright|mypy|rustfmt|cargo)\b", re.I)


def _python_input(text: bytes) -> bytes:
    # The compiler treats a lone CR as a newline, unlike BytesIO.readline (#1335).
    if b"\r" in text:
        return text
    lines = text.split(b"\n")
    between_statements = True
    omit = set()
    try:
        for token in tokenize.tokenize(io.BytesIO(text).readline):
            if token.type == tokenize.ERRORTOKEN:
                return text
            if token.type == tokenize.COMMENT:
                i = token.start[0] - 1
                line = lines[i].lstrip(b" \t")
                # Removing a line must never promote a third-line encoding cookie (#1335).
                if i - len(omit) < 2 and re.search(rb"coding[:=]", line):
                    return text
                if (between_statements and line.startswith(b"# ") and not _DIRECTIVE.search(line[2:])
                        and not (i and lines[i - 1].endswith(b"\\"))):
                    omit.add(i)
            elif token.type == tokenize.NEWLINE:
                between_statements = True
            elif token.type not in (tokenize.ENCODING, tokenize.NL, tokenize.INDENT, tokenize.DEDENT):
                between_statements = False
    except (SyntaxError, UnicodeError, tokenize.TokenError):
        return text
    return b"\n".join(line for i, line in enumerate(lines) if i not in omit)


def _rust_input(text: bytes) -> bytes:
    # Only a suffix after the last line of code. An interior // can be raw
    # string data, and /// and //! can be attributes visible to macros.
    lines = text.split(b"\n")
    end = len(lines)
    comment = False
    while end:
        line = lines[end - 1].lstrip(b" \t")
        if line:
            if (not line.startswith(b"// ") or _DIRECTIVE.search(line[3:])
                    or b'"' in line or b"*/" in line or b"/*" in line):
                break
            comment = True
        end -= 1
    return b"\n".join(lines[:end]) + b"\n" if end and comment else text


def engine_input_fingerprint(root: Path, manifest: Iterable[str]) -> str:
    """Hash relative paths and source bytes after normalizing CRLF and safe comments (#1335)."""
    digest = hashlib.sha256()
    for path in manifest_files(root, manifest):
        text = path.read_bytes().replace(b"\r\n", b"\n")
        if path.suffix == ".py":
            text = _python_input(text)
        elif path.suffix == ".rs":
            text = _rust_input(text)
        digest.update(path.relative_to(root).as_posix().encode() + b"\0" + hashlib.sha256(text).digest())
    return digest.hexdigest()


def content_fingerprint(dataset: dict) -> str:
    """SHA-256 of a dataset's numbers and provenance: everything but the `fingerprints` block and
    the volatile preparation fields, as sorted compact JSON."""
    content = {k: v for k, v in dataset.items() if k not in ("fingerprints", "prepared")}
    return hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def verification_record(dataset: dict, current: str) -> dict:
    """Bind a successful comparison to this build, its content and the exact engine checked."""
    return {
        "engine_input": current,
        "built_input": dataset["fingerprints"]["engine_input"],
        "content": dataset["fingerprints"]["content"],
        "save_sha256": dataset["source"]["sha256"],
    }


def is_current(dataset: dict, current: str) -> bool:
    """Call after loader validation so the content checksum has already been checked."""
    stamps = dataset["fingerprints"]
    return stamps["engine_input"] == current or stamps.get("verified") == verification_record(dataset, current)


def valid_earth_source(source: dict) -> bool:
    """The served dataset is self-contained. Only the offline preflight needs the registry."""
    version = source.get("earth_version")
    if not isinstance(version, str) or not re.fullmatch("etopo-[0-9a-f]{16}", version):
        return False
    return all(isinstance(source.get(key), str) and re.fullmatch("[0-9a-f]{64}", source[key])
               for key in ("raw_sha256", "history_sha256", "sha256"))
