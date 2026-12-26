#!/usr/bin/env python3
"""Swarm harness: call a headless agent CLI (codex, claude, muse, antigravity, deepseek) with a task.

`deepseek` runs DeepSeek models through DeepInfra using the OpenCode CLI (`opencode`).

Unlike bin/peer_review.py, which only knows how to ask for a peer review, this harness
hands an agent an arbitrary task brief in a detached worktree and collects its log and
output files. Use it for one-off jobs an author agent wants another agent to do, such as
generating documentation images, drafting a probe script, or gathering information.

State and outputs live in $(git rev-parse --git-common-dir)/mantle-bloom-handoff/swarm/,
which all worktrees on the machine share and which never enters Git. Output files the
agent writes go to swarm/<task-id>/out/ there; the caller copies what it wants to keep.

Usage:
    python3 bin/swarm.py doctor
    python3 bin/swarm.py call --agent codex --task "Generate ..." [--model gpt-6-luna]
                              [--branch muse/simulation-model-docs] [--worktree-root PATH]
    python3 bin/swarm.py list
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

AGENTS = ("codex", "claude", "muse", "antigravity", "deepseek")
DEFAULT_MODELS = {"codex": "gpt-6-luna", "claude": "claude-sonnet-5-6", "muse": "muse-wonder-1.0",
                  "antigravity": "gemini-4-hydrogen-medium",
                  "deepseek": "deepinfra/deepseek-ai/DeepSeek-V4.1-Flash-1214"}
AGENT_BINARIES = {"antigravity": "agy", "deepseek": "opencode"}


def resolve_binary(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    home = Path.home()
    candidates = [home / ".local" / "bin" / name, home / "bin" / name,
                  Path("/opt/homebrew/bin") / name, Path("/usr/local/bin") / name]
    if name == "codex":
        candidates.append(Path("/Applications/Codex.app/Contents/Resources/codex-cli/bin/codex"))
    if name == "antigravity":
        name = "agy"
        candidates.append(home / ".gemini" / "bin" / "agy")
        found = shutil.which(name)
        if found:
            return found
    for cand in candidates:
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return name


def state_dir() -> Path:
    out = subprocess.run(["git", "rev-parse", "--git-common-dir"],
                         capture_output=True, text=True, check=True).stdout.strip()
    root = Path(out)
    if not root.is_absolute():
        root = (Path.cwd() / root).resolve()
    path = root / "mantle-bloom-handoff" / "swarm"
    path.mkdir(parents=True, exist_ok=True)
    return path


def slug(text: str) -> str:
    words = re.findall(r"[a-z0-9]+", text.lower())[:6]
    return "-".join(words) or "task"


def build_command(agent: str, model: str, worktree: Path, writable: Path, prompt: str) -> list[str]:
    if agent == "codex":
        cmd = [resolve_binary("codex"), "exec", "--cd", str(worktree), "-m", model,
               "-s", "workspace-write", "-c", "sandbox_workspace_write.network_access=true",
               "--add-dir", str(writable)]
    elif agent == "claude":
        cmd = [resolve_binary("claude"), "-p", "--model", model,
               "--output-format", "stream-json", "--verbose", "--add-dir", str(writable),
               "--add-dir", str(worktree)]
    elif agent == "muse":
        cmd = [resolve_binary("muse"), "exec", "--workspace", str(worktree),
               "--model", model, "--trust-workspace", "--approval-mode", "never",
               "--disable-request-user-input", "--json"]
    elif agent == "deepseek":
        cmd = [resolve_binary("opencode"), "run", "--model", model,
               "--agent", "build", "--format", "json", "--auto", "--archived"]
    else:  # antigravity
        cmd = [resolve_binary("antigravity"), "--model", model,
               "--output-format", "stream-json", "--add-dir", str(writable)]
    cmd.append(prompt)
    return cmd


def doctor() -> int:
    for agent in AGENTS:
        binary = resolve_binary(AGENT_BINARIES.get(agent, agent))
        ok = shutil.which(binary) or Path(binary).is_file()
        print(f"{agent}: {'ok' if ok else 'MISSING'} ({binary})")
    print(f"state: {state_dir()}")
    return 0


def call(args: argparse.Namespace) -> int:
    state = state_dir()
    task_id = f"{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}-{slug(args.task)}"
    task_dir = state / task_id
    out_dir = task_dir / "out"
    out_dir.mkdir(parents=True, exist_ok=True)

    ref = args.branch or "HEAD"
    sha = subprocess.run(["git", "rev-parse", ref], capture_output=True, text=True,
                         check=True).stdout.strip()
    root = Path(args.worktree_root) if args.worktree_root else Path.cwd().parent
    worktree = root / f"mantle-bloom-swarm-{task_id}"
    subprocess.run(["git", "worktree", "add", "--detach", str(worktree), sha],
                   check=True, capture_output=True, text=True)

    prompt = (
        f"{args.task}\n\n"
        "Instructions from the swarm harness: work only inside this detached worktree. "
        f"Write every output file you produce to {out_dir} (you have write access there), "
        "and also copy final deliverables into the worktree paths the task names. "
        "Do not commit, push, open pull requests, or post comments. "
        "End with a short summary of what you produced and the exact file paths."
    )
    record = {"id": task_id, "agent": args.agent, "model": args.model or DEFAULT_MODELS[args.agent],
              "task": args.task, "sha": sha, "worktree": str(worktree),
              "out": str(out_dir), "started": datetime.now(timezone.utc).isoformat()}
    (task_dir / "task.json").write_text(json.dumps(record, indent=2))

    cmd = build_command(args.agent, record["model"], worktree, out_dir, prompt)
    print(f"swarm: {args.agent} ({record['model']}) -> {worktree}")
    print(f"swarm: outputs -> {out_dir}")
    with (task_dir / "run.log").open("wb") as log:
        proc = subprocess.run(cmd, cwd=str(worktree), stdin=subprocess.DEVNULL,
                              stdout=log, stderr=subprocess.STDOUT, timeout=args.timeout)
    record["exit_code"] = proc.returncode
    record["finished"] = datetime.now(timezone.utc).isoformat()
    record["outputs"] = sorted(str(p.relative_to(out_dir)) for p in out_dir.rglob("*") if p.is_file())
    (task_dir / "task.json").write_text(json.dumps(record, indent=2))
    print(f"swarm: exit {proc.returncode}; outputs: {record['outputs']}")
    print(f"swarm: worktree kept at {worktree} (remove with: git worktree remove --force {worktree})")
    tail = (task_dir / "run.log").read_bytes()[-2000:].decode(errors="replace")
    print("--- log tail ---\n" + tail)
    return proc.returncode


def list_tasks() -> int:
    for path in sorted(state_dir().glob("*/task.json")):
        rec = json.loads(path.read_text())
        print(f"{rec['id']}  {rec['agent']}  exit={rec.get('exit_code')}  {rec['task'][:80]}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor")
    sub.add_parser("list")
    call_p = sub.add_parser("call")
    call_p.add_argument("--agent", choices=AGENTS, default="codex")
    call_p.add_argument("--task", required=True)
    call_p.add_argument("--model")
    call_p.add_argument("--branch", help="Git ref for the detached worktree (default HEAD).")
    call_p.add_argument("--worktree-root", help="Parent dir for the worktree (default: beside the checkout).")
    call_p.add_argument("--timeout", type=int, default=1200)
    args = parser.parse_args()
    if args.command == "doctor":
        return doctor()
    if args.command == "list":
        return list_tasks()
    return call(args)


if __name__ == "__main__":
    sys.exit(main())
