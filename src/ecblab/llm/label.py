"""LLM labelling of statement changes, with cost as a first-class concern.

Cost levers, in the order they matter here:
1. Model: start with the cheapest (Claude Haiku 5.5) and only move up if the
   measured accuracy on human-labelled data says so.
2. Packing: ~20 items per request. The instructions are sent once per request
   instead of once per item. (They are too short to prompt-cache: caching
   needs a prefix of a few thousand tokens.)
3. Low effort: classification does not need long thinking; effort is measured,
   not assumed (low vs medium on the validation set).
4. Batch API for the full run: half price, results within hours.
5. A local response cache keyed by (prompt version, model, effort, items):
   re-running never pays twice.

Output is constrained with structured outputs (a JSON schema), so every
response parses and every label is one of the allowed values.
"""
from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

PROMPT_VERSION = "v1"
SENTENCE_STANCES = ("hawkish", "dovish", "neutral", "irrelevant")
CHANGE_STANCES = ("hawkish", "dovish", "neutral")
PACK = 20
TOPICS = (
    "policy_rates",        # the decision itself, rate levels
    "forward_guidance",    # expected path of rates / purchases
    "inflation",
    "growth",              # activity, labour market, demand
    "risks",               # balance of risks, uncertainty
    "balance_sheet",       # asset purchases, lending operations
    "financial_conditions",  # credit, money, markets, exchange rate
    "other",               # procedure, structural reforms, fiscal policy
)

# $ per 1M tokens (input, output), standard API; batch is half. Thinking is billed as output.
PRICES = {"claude-haiku-5-5": (0.10, 0.50), "claude-sonnet-5-5": (2.00, 10.00), "claude-opus-5-5": (4.00, 20.00)}

SYSTEM = f"""\
You label sentences from European Central Bank (ECB) monetary policy communication for a rates research desk.

You receive items. Each item is one CHANGE between two consecutive ECB statements:
- "modified": BEFORE is the old wording, AFTER the new wording of the same sentence.
- "added": only AFTER (a new sentence; BEFORE is absent).
- "deleted": only BEFORE (a sentence that was dropped; AFTER is absent).

For every item return:

before_stance / after_stance: the stance of that sentence on its own (null if absent):
- hawkish: supports contractionary policy (higher rates, less accommodation): inflation
  or inflation risks higher, growth or labour market stronger, tightening signals.
- dovish: supports expansionary policy (lower rates, more accommodation): inflation lower
  or contained, growth weaker, downside risks, easing or purchase signals.
- neutral: monetary-policy relevant but neither, or both in balance.
- irrelevant: not related to monetary policy (procedure, greetings, unrelated topics).

change_stance: what the CHANGE signals relative to the previous statement:
- hawkish / dovish: the change moves the message towards tighter / looser policy.
  A deleted sentence is judged by what its removal means (dropping a dovish phrase
  such as "or lower levels" is hawkish). An added sentence by its own content.
- neutral: no directional information (data updated in line with the message,
  rewording, dates, procedure).
If signals are mixed, choose the one a rates market would trade on; if balanced, neutral.

topic: the one topic the item is mainly about: {", ".join(TOPICS)}.

Judge from the text only. Return one result per item, with the same id.
"""

SCHEMA = {
    "type": "object",
    "properties": {
        "results": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "before_stance": {"anyOf": [{"type": "string", "enum": list(SENTENCE_STANCES)}, {"type": "null"}]},
                    "after_stance": {"anyOf": [{"type": "string", "enum": list(SENTENCE_STANCES)}, {"type": "null"}]},
                    "change_stance": {"type": "string", "enum": list(CHANGE_STANCES)},
                    "topic": {"type": "string", "enum": list(TOPICS)},
                },
                "required": ["id", "before_stance", "after_stance", "change_stance", "topic"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["results"],
    "additionalProperties": False,
}


@dataclass(frozen=True)
class Item:
    id: str
    op: str  # modified | added | deleted | moved
    before: str | None
    after: str | None
    heading: str | None = None

    def render(self) -> dict[str, Any]:
        d: dict[str, Any] = {"id": self.id, "type": "modified" if self.op == "moved" else self.op}
        if self.heading:
            d["section"] = self.heading
        if self.before:
            d["BEFORE"] = self.before
        if self.after:
            d["AFTER"] = self.after
        return d


@dataclass
class Usage:
    requests: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cached_requests: int = 0
    by_model: dict[str, list[int]] = field(default_factory=dict)

    def add(self, model: str, inp: int, out: int) -> None:
        self.requests += 1
        self.input_tokens += inp
        self.output_tokens += out
        m = self.by_model.setdefault(model, [0, 0])
        m[0] += inp
        m[1] += out

    def cost(self, batch: bool = False) -> float:
        total = sum(i / 1e6 * PRICES[m][0] + o / 1e6 * PRICES[m][1] for m, (i, o) in self.by_model.items())
        return total / 2 if batch else total


def params(items: list[Item], model: str, effort: str) -> dict[str, Any]:
    """Request parameters for one packed request (shared by sync and batch paths)."""
    lines = "\n".join(json.dumps(it.render(), ensure_ascii=False) for it in items)
    return {
        "model": model,
        # Room for adaptive thinking plus ~60 tokens of JSON per item.
        "max_tokens": 4000 + 120 * len(items),
        "system": SYSTEM,
        "output_config": {"effort": effort, "format": {"type": "json_schema", "schema": SCHEMA}},
        "messages": [{"role": "user", "content": f"Label these {len(items)} items:\n{lines}"}],
    }


def parse(message: Any, items: list[Item]) -> dict[str, dict]:
    """Validate a response against the request: every id back exactly once."""
    if message.stop_reason != "end_turn":
        raise ValueError(f"stop_reason={message.stop_reason}")
    text = next(b.text for b in message.content if b.type == "text")
    results = {r["id"]: r for r in json.loads(text)["results"]}
    missing = {it.id for it in items} - results.keys()
    if missing:
        raise ValueError(f"missing ids {sorted(missing)[:3]}")
    return {it.id: results[it.id] for it in items}


class Cache:
    """Append-only JSONL: request hash -> parsed results and usage."""

    def __init__(self, path: Path):
        self.path = path
        self.data: dict[str, dict] = {}
        if path.exists():
            for line in path.read_text().splitlines():
                d = json.loads(line)
                self.data[d["key"]] = d

    @staticmethod
    def key(p: dict[str, Any]) -> str:
        return hashlib.sha256((PROMPT_VERSION + json.dumps(p, sort_keys=True)).encode()).hexdigest()[:24]

    def get(self, key: str) -> dict | None:
        return self.data.get(key)

    def put(self, key: str, row: dict) -> None:
        row = {"key": key, **row}
        self.data[key] = row
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def chunks(items: list[Item], n: int = PACK) -> Iterable[list[Item]]:
    for i in range(0, len(items), n):
        yield items[i : i + n]


def label_sync(client: Any, items: list[Item], model: str, effort: str, cache: Cache,
               usage: Usage) -> dict[str, dict]:
    """Small runs (evaluation): one request per pack, synchronously, cached."""
    out: dict[str, dict] = {}
    for pack in chunks(items):
        p = params(pack, model, effort)
        k = Cache.key(p)
        hit = cache.get(k)
        if hit is None:
            msg = client.messages.create(**p)
            hit = {"model": model, "effort": effort, "results": parse(msg, pack),
                   "input_tokens": msg.usage.input_tokens, "output_tokens": msg.usage.output_tokens}
            cache.put(k, hit)
            usage.add(model, msg.usage.input_tokens, msg.usage.output_tokens)
        else:
            usage.cached_requests += 1
        out.update(hit["results"])
    return out


class SubscriptionClient:
    """Same interface as `anthropic.Anthropic().messages`, backed by the Claude Code CLI.

    Runs `claude -p` headless on a Claude subscription (CLAUDE_CONFIG_DIR picks the
    account): no API key, no credit balance, usage counts against the plan's limits.
    Tools, settings, MCP and session history are all off, so the call is a plain
    model request with our system prompt and JSON schema. Model ids map to CLI aliases.
    """

    ALIASES = {"claude-haiku-5-5": "haiku", "claude-sonnet-5-5": "sonnet", "claude-opus-5-5": "opus"}

    def __init__(self, config_dir: str | None = None, timeout: int = 600):
        self.config_dir = config_dir
        self.timeout = timeout
        self.messages = self

    def create(self, *, model: str, system: str, messages: list[dict], output_config: dict, **_: Any) -> Any:
        import os
        import subprocess
        from types import SimpleNamespace

        env = dict(os.environ)
        if self.config_dir:
            env["CLAUDE_CONFIG_DIR"] = os.path.expanduser(self.config_dir)
        cmd = ["claude", "-p", messages[0]["content"], "--model", self.ALIASES.get(model, model),
               "--system-prompt", system, "--tools", "", "--setting-sources", "", "--strict-mcp-config",
               "--no-session-persistence", "--output-format", "json",
               "--effort", output_config["effort"], "--json-schema", json.dumps(output_config["format"]["schema"])]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=self.timeout, env=env, cwd="/")
        try:
            d = json.loads(proc.stdout)
        except json.JSONDecodeError:
            raise RuntimeError(f"claude CLI failed ({proc.returncode}): {(proc.stderr or proc.stdout)[:300]}") from None
        if d.get("is_error") or d.get("structured_output") is None:
            raise RuntimeError(f"claude CLI error: {str(d.get('result'))[:300]}")
        u = d.get("usage", {})
        inp = u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0) + u.get("cache_read_input_tokens", 0)
        return SimpleNamespace(
            stop_reason="end_turn",
            content=[SimpleNamespace(type="text", text=json.dumps(d["structured_output"]))],
            usage=SimpleNamespace(input_tokens=inp, output_tokens=u.get("output_tokens", 0)),
        )
