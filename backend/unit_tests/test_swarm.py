"""Tests for bin/swarm.py: headless agent CLI command builders."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "bin" / "swarm.py"
spec = importlib.util.spec_from_file_location("swarm", SCRIPT)
assert spec is not None and spec.loader is not None
swarm = importlib.util.module_from_spec(spec)
sys.modules["swarm"] = swarm
spec.loader.exec_module(swarm)


def test_deepseek_swarm_command_uses_opencode_with_model_and_prompt(tmp_path):
    model = "deepinfra/deepseek-ai/DeepSeek-V4.1-Flash-1214"
    cmd = swarm.build_command(
        "deepseek", model, tmp_path / "wt", tmp_path / "out", "Generate a figure"
    )
    assert cmd[0].endswith("opencode")
    assert cmd[1:10] == [
        "run",
        "--model",
        model,
        "--agent",
        "build",
        "--format",
        "json",
        "--auto",
        "--archived",
    ]
    assert cmd[-1] == "Generate a figure"
    assert "deepseek" in swarm.AGENTS
    assert swarm.DEFAULT_MODELS["deepseek"] == model
    assert swarm.DEFAULT_MODELS["claude"] == "claude-sonnet-5-6"
    assert swarm.AGENT_BINARIES["deepseek"] == "opencode"
