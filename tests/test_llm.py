"""Labeller plumbing with a fake client: packing, parsing, caching, cost. No API calls."""
import json
from types import SimpleNamespace

import pytest

from ecblab.llm.evaluate import metrics, three_class
from ecblab.llm.label import SCHEMA, Cache, Item, Usage, label_sync, params, parse


def fake_message(results, stop="end_turn", inp=1000, out=200):
    return SimpleNamespace(
        stop_reason=stop,
        content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=json.dumps({"results": results}))],
        usage=SimpleNamespace(input_tokens=inp, output_tokens=out),
    )


class FakeClient:
    def __init__(self):
        self.calls = []
        self.messages = self

    def create(self, **p):
        self.calls.append(p)
        ids = [json.loads(line)["id"] for line in p["messages"][0]["content"].splitlines()[1:]]
        return fake_message([{"id": i, "before_stance": None, "after_stance": "dovish",
                              "change_stance": "dovish", "topic": "inflation"} for i in ids])


def items(n):
    return [Item(id=f"x{i}", op="added", before=None, after=f"Sentence {i}.") for i in range(n)]


def test_params_pack_items_and_constrain_output():
    p = params(items(3), "claude-haiku-5-5", "low")
    assert p["output_config"] == {"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}}
    lines = p["messages"][0]["content"].splitlines()
    assert lines[0] == "Label these 3 items:" and json.loads(lines[1]) == {"id": "x0", "type": "added", "AFTER": "Sentence 0."}


def test_moved_is_sent_as_modified_and_absent_sides_are_omitted():
    it = Item(id="m", op="moved", before="Old.", after="New.", heading="Inflation")
    assert it.render() == {"id": "m", "type": "modified", "section": "Inflation", "BEFORE": "Old.", "AFTER": "New."}


def test_parse_rejects_truncated_or_incomplete_responses():
    with pytest.raises(ValueError, match="stop_reason"):
        parse(fake_message([], stop="max_tokens"), items(1))
    with pytest.raises(ValueError, match="missing ids"):
        parse(fake_message([]), items(1))


def test_label_sync_packs_caches_and_counts_cost(tmp_path):
    client, usage = FakeClient(), Usage()
    cache = Cache(tmp_path / "c.jsonl")
    out = label_sync(client, items(45), "claude-haiku-5-5", "low", cache, usage)
    assert len(out) == 45 and len(client.calls) == 3          # 20 + 20 + 5
    assert usage.cost() == pytest.approx(3 * (1000 * 0.10 + 200 * 0.50) / 1e6)
    again = Usage()
    label_sync(client, items(45), "claude-haiku-5-5", "low", Cache(tmp_path / "c.jsonl"), again)
    assert len(client.calls) == 3 and again.cached_requests == 3   # read back from disk, nothing paid


def test_metrics():
    gold = ["hawkish", "dovish", "neutral", "neutral", "irrelevant"]
    pred = ["hawkish", "neutral", "neutral", "neutral", "neutral"]
    m = metrics(gold, pred)
    assert m["accuracy"] == 0.6 and m["confusion"]["dovish"]["neutral"] == 1
    assert three_class(gold) == ["hawkish", "dovish", "neutral", "neutral", "neutral"]
    assert metrics(gold, gold)["kappa"] == 1.0
