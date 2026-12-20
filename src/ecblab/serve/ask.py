"""Research assistant: Claude answers questions by calling the ecblab MCP tools.

Runs the Claude Code CLI headless on a subscription (no API key, no credits), with
only our MCP server connected: built-in tools (shell, files, web) are off, and only
the mcp__ecblab__* tools are allowed. The answer comes back with the list of tool
calls it made, so every number in it can be traced to a query.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

TOOLS = ["list_meetings", "get_meeting", "get_changes", "rank_meetings",
         "event_study_results", "describe_tables", "run_sql"]
SYSTEM = """You are a research assistant for a multi-asset investment team, answering
questions about ECB monetary policy statements and the euro rates reaction.
Use the ecblab tools for every fact and number; never answer from memory.
Quote dates as YYYY-MM-DD and give units (bp). Keep answers short: the number or
finding first, then one or two sentences of context. If the data does not cover the
question, say so plainly. Do not describe your process or mention tools in the answer."""


@dataclass
class Answer:
    text: str
    tool_calls: list[dict] = field(default_factory=list)
    turns: int = 0
    cost_usd: float = 0.0  # API-equivalent cost reported by the CLI; billed to the plan, not paid


def mcp_config(db: Path) -> str:
    return json.dumps({"mcpServers": {"ecblab": {
        "command": sys.executable, "args": ["-m", "ecblab.serve.mcp_server"],
        "env": {"ECBLAB_DB": str(db.resolve())}}}})


def ask(question: str, db: Path, model: str = "haiku", config_dir: str | None = None,
        max_turns: int = 12, timeout: int = 300) -> Answer:
    env = dict(os.environ)
    if config_dir:
        env["CLAUDE_CONFIG_DIR"] = os.path.expanduser(config_dir)
    cmd = ["claude", "-p", question, "--model", model, "--system-prompt", SYSTEM,
           "--tools", "", "--setting-sources", "", "--strict-mcp-config", "--mcp-config", mcp_config(db),
           "--allowedTools", *[f"mcp__ecblab__{t}" for t in TOOLS],
           "--max-turns", str(max_turns), "--no-session-persistence",
           "--output-format", "stream-json", "--verbose"]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env, cwd="/")
    calls, final = [], None
    for line in proc.stdout.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ev.get("type") == "assistant":
            for block in ev["message"].get("content", []):
                if block.get("type") == "tool_use":
                    calls.append({"tool": block["name"].removeprefix("mcp__ecblab__"), "input": block["input"]})
        elif ev.get("type") == "result":
            final = ev
    if final is None:
        raise RuntimeError(f"claude CLI failed ({proc.returncode}): {(proc.stderr or proc.stdout)[-300:]}")
    if final.get("is_error"):
        raise RuntimeError(f"claude CLI error: {str(final.get('result'))[:300]}")
    return Answer(final.get("result", ""), calls, final.get("num_turns", 0), final.get("total_cost_usd", 0.0))
