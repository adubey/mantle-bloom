#!/usr/bin/env python3
"""Generate typed Python, Rust, and TypeScript modules from constants/shared_constants.json.

Usage:
    python3 bin/generate_constants.py          # write generated files
    python3 bin/generate_constants.py --check  # exit 1 if any generated file is out of date

Only stdlib modules are used so this can run in CI without extra dependencies (#1504).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC_PATH = ROOT / "constants" / "shared_constants.json"

PY_OUT = ROOT / "backend" / "app" / "_generated_constants.py"
RS_OUT = ROOT / "backend" / "rust" / "src" / "generated_constants.rs"
TS_OUT = ROOT / "frontend" / "src" / "generatedConstants.ts"


def _fmt_scalar(ty: str, val: object) -> str | None:
    if ty == "f64":
        return repr(float(val))
    if ty in ("i64", "usize"):
        return str(int(val))
    if ty == "str":
        return json.dumps(str(val))
    return None


def _fmt_py_val(entry: dict) -> str:
    ty = entry["type"]
    val = entry["value"]
    scalar = _fmt_scalar(ty, val)
    if scalar is not None:
        return scalar
    if ty == "u8[3]":
        return "(" + ", ".join(str(int(x)) for x in val) + ")"
    if ty in ("f64[3]", "f64[]"):
        return "(" + ", ".join(repr(float(x)) for x in val) + ")"
    if ty == "f64[][3]":
        rows = ["(" + ", ".join(repr(float(x)) for x in row) + ")" for row in val]
        return "(\n" + ",\n".join(f"    {r}" for r in rows) + ",\n)"
    raise ValueError(f"Unsupported constant type: {ty!r}")


def _fmt_rs_val(entry: dict) -> tuple[str, str]:
    ty = entry["type"]
    val = entry["value"]
    scalar = _fmt_scalar(ty, val)
    if scalar is not None:
        return ("&str" if ty == "str" else ty), scalar
    if ty == "u8[3]":
        return "[u8; 3]", "[" + ", ".join(str(int(x)) for x in val) + "]"
    if ty == "f64[3]":
        return "[f64; 3]", "[" + ", ".join(repr(float(x)) for x in val) + "]"
    if ty == "f64[]":
        return f"[f64; {len(val)}]", "[" + ", ".join(repr(float(x)) for x in val) + "]"
    if ty == "f64[][3]":
        rows = ["[" + ", ".join(repr(float(x)) for x in row) + "]" for row in val]
        return f"[[f64; 3]; {len(val)}]", "[\n" + ",\n".join(f"    {r}" for r in rows) + ",\n]"
    raise ValueError(f"Unsupported constant type: {ty!r}")


def _fmt_ts_val(entry: dict) -> str:
    ty = entry["type"]
    val = entry["value"]
    scalar = _fmt_scalar(ty, val)
    if scalar is not None:
        return scalar
    if ty in ("u8[3]", "f64[3]", "f64[]"):
        return "[" + ", ".join(str(int(x)) if ty == "u8[3]" else repr(float(x)) for x in val) + "] as const"
    if ty == "f64[][3]":
        rows = ["[" + ", ".join(repr(float(x)) for x in row) + "]" for row in val]
        return "[\n" + ",\n".join(f"  {r}" for r in rows) + ",\n] as const"
    raise ValueError(f"Unsupported constant type: {ty!r}")


def _for_target(constants: dict[str, dict], target: str) -> dict[str, dict]:
    return {
        name: entry
        for name, entry in constants.items()
        if target in entry.get("targets", ("py", "rs", "ts"))
    }


def render_python(constants: dict[str, dict]) -> str:
    lines = [
        '"""Generated from constants/shared_constants.json by bin/generate_constants.py.',
        "",
        "Do not edit by hand; edit constants/shared_constants.json and re-run the generator (#1504).",
        '"""',
        "",
    ]
    for name, entry in _for_target(constants, "py").items():
        if entry.get("doc"):
            lines.append(f"# {entry['doc']}")
        lines.append(f"{name} = {_fmt_py_val(entry)}")
    lines.append("")
    return "\n".join(lines)


def render_rust(constants: dict[str, dict]) -> str:
    lines = [
        "// Generated from constants/shared_constants.json by bin/generate_constants.py.",
        "// Do not edit by hand; edit constants/shared_constants.json and re-run the generator (#1504).",
        "",
    ]
    for name, entry in _for_target(constants, "rs").items():
        rs_ty, rs_val = _fmt_rs_val(entry)
        if entry.get("doc"):
            lines.append(f"/// {entry['doc']}")
        lines.append("#[allow(dead_code)]")
        lines.append(f"pub const {name}: {rs_ty} = {rs_val};")
    lines.append("")
    return "\n".join(lines)


def render_typescript(constants: dict[str, dict]) -> str:
    lines = [
        "// Generated from constants/shared_constants.json by bin/generate_constants.py.",
        "// Do not edit by hand; edit constants/shared_constants.json and re-run the generator (#1504).",
        "",
    ]
    for name, entry in _for_target(constants, "ts").items():
        if entry.get("doc"):
            lines.append(f"// {entry['doc']}")
        lines.append(f"export const {name} = {_fmt_ts_val(entry)};")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate cross-language constants.")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify generated files match constants/shared_constants.json without writing.",
    )
    args = parser.parse_args(argv)

    spec = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
    constants: dict[str, dict] = spec["constants"]

    outputs = {
        PY_OUT: render_python(constants),
        RS_OUT: render_rust(constants),
        TS_OUT: render_typescript(constants),
    }

    stale: list[Path] = []
    for path, content in outputs.items():
        current = path.read_text(encoding="utf-8") if path.exists() else None
        if current != content:
            if args.check:
                stale.append(path)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8")
                print(f"wrote {path.relative_to(ROOT)}")

    if stale:
        for path in stale:
            print(
                f"STALE: {path.relative_to(ROOT)} (run `python3 bin/generate_constants.py`)",
                file=sys.stderr,
            )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
