"""Full labelling run: export changes -> label in packs (resumable) -> load into the lake.

Three steps, so the long middle one needs no Spark and can stop and resume freely:

1. export: silver.sentence_alignment -> data/llm/changes.jsonl (every non-unchanged op).
2. label:  packs of 20, a few in parallel, through the response cache. Every request
   that finished is on disk, so a stop (limit, crash, Ctrl+C) loses at most the packs
   in flight. Between rounds it checks the subscription's usage: past 80% of the 5-hour
   window it sleeps until the reset; past 85% of the week it stops.
3. load:   cached results -> landing/ecb_llm/change_label.jsonl -> silver.change_label.
"""
from __future__ import annotations

import json
import logging
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ecblab.llm.label import Cache, Item, Usage, chunks, params, parse

log = logging.getLogger(__name__)

FIVE_HOUR_MAX, WEEK_MAX = 80, 85


def change_id(meeting_date: str, align_seq: int) -> str:
    return f"{meeting_date}#{align_seq:03d}"


def export(lake, path: Path) -> int:
    from pyspark.sql import functions as F

    rows = (lake.read("silver", "sentence_alignment").filter(F.col("op") != "unchanged")
            .select("meeting_date", "align_seq", "op", "prev_sentence", "sentence")
            .orderBy("meeting_date", "align_seq").collect())
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        for r in rows:
            f.write(json.dumps({"id": change_id(str(r.meeting_date), r.align_seq), "op": r.op,
                                "before": r.prev_sentence, "after": r.sentence}, ensure_ascii=False) + "\n")
    return len(rows)


def export_qa(lake, path: Path) -> int:
    """ECB answer sentences from the press-conference Q&A, as single 'added' sentences:
    the same input shape as the phase 6 validation set, so the same labeller applies."""
    from pyspark.sql import functions as F

    rows = (lake.read("silver", "qa_sentences").filter(F.col("role") == "answer")
            .select("qa_sentence_id", "sentence").orderBy("qa_sentence_id").collect())
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        for r in rows:
            f.write(json.dumps({"id": r.qa_sentence_id, "op": "added", "before": None, "after": r.sentence},
                               ensure_ascii=False) + "\n")
    return len(rows)


def collect_qa(items: list[Item], model: str, effort: str, cache: Cache) -> list[dict]:
    rows = []
    for pack in chunks(items):
        hit = cache.get(Cache.key(params(pack, model, effort)))
        if hit is None:
            continue
        for it in pack:
            r = hit["results"][it.id]
            rows.append({"qa_sentence_id": it.id, "meeting_date": it.id.split("#")[0],
                         # The schema allows null (an absent sentence); here the sentence always
                         # exists, so a null means "no stance": counted as irrelevant (1 of 40,323).
                         "stance": r["after_stance"] or "irrelevant", "topic": r["topic"],
                         "model": model, "effort": effort})
    return rows


def load_qa(lake, rows: list[dict]) -> int:
    from ecblab.lake.silver import QA_LABEL_FILE, build_qa_label

    path = Path(lake.landing(*QA_LABEL_FILE))
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        for row in sorted(rows, key=lambda r: r["qa_sentence_id"]):
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return lake.overwrite(build_qa_label(lake), "silver", "qa_label")


def load_items(path: Path) -> list[Item]:
    return [Item(**json.loads(line)) for line in path.read_text().splitlines()]


def usage_ok() -> tuple[bool, float]:
    """(may continue, seconds to sleep). Fresh reading via `ajan limit --taze`."""
    try:
        out = subprocess.run(["ajan", "limit", "--taze", "--json"], capture_output=True, text=True, timeout=180).stdout
        acc = json.loads(out)["claude2"]
    except Exception as e:  # no reading: continue, the CLI itself errors at the hard limit
        log.warning("usage check failed: %s", e)
        return True, 0
    week, five = acc["hafta"]["yuzde"], acc["bes_saat"]["yuzde"]
    log.info("subscription usage: 5h %s%%, week %s%%", five, week)
    if week >= WEEK_MAX:
        return False, 0
    if five >= FIVE_HOUR_MAX:
        return True, max(60.0, acc["bes_saat"]["sifirlanma"] - time.time() + 60)
    return True, 0


def label_all(client, items: list[Item], model: str, effort: str, cache: Cache,
              workers: int = 3, round_packs: int = 30) -> dict:
    packs = [p for p in chunks(items) if cache.get(Cache.key(params(p, model, effort))) is None]
    log.info("%d items, %d packs to label (%d already cached)", len(items), len(packs),
             len(list(chunks(items))) - len(packs))
    usage, failed = Usage(), []

    def one(pack: list[Item]) -> None:
        p = params(pack, model, effort)
        for attempt in range(3):
            try:
                msg = client.messages.create(**p)
                cache.put(Cache.key(p), {"model": model, "effort": effort, "results": parse(msg, pack),
                                         "input_tokens": msg.usage.input_tokens,
                                         "output_tokens": msg.usage.output_tokens})
                usage.add(model, msg.usage.input_tokens, msg.usage.output_tokens)
                return
            except Exception as e:
                log.warning("pack %s attempt %d: %s", pack[0].id, attempt + 1, str(e)[:200])
                time.sleep(10 * (attempt + 1))
        failed.append(pack[0].id)

    done = 0
    with ThreadPoolExecutor(workers) as pool:
        for start in range(0, len(packs), round_packs):
            ok, sleep = usage_ok()
            if not ok:
                log.warning("weekly usage limit reached: stopping; run again after the reset")
                break
            if sleep:
                log.warning("5-hour window nearly full: sleeping %.0f min", sleep / 60)
                time.sleep(sleep)
            list(pool.map(one, packs[start:start + round_packs]))
            done = min(start + round_packs, len(packs))
            log.info("packs %d/%d, failed %d, api-equivalent $%.3f", done, len(packs), len(failed), usage.cost())
    return {"packs_total": len(packs), "packs_done": done, "failed": failed,
            "requests": usage.requests, "api_equiv_cost_usd": round(usage.cost(), 3)}


def collect(items: list[Item], model: str, effort: str, cache: Cache) -> list[dict]:
    rows = []
    for pack in chunks(items):
        hit = cache.get(Cache.key(params(pack, model, effort)))
        if hit is None:
            continue
        for it in pack:
            r = hit["results"][it.id]
            md, seq = it.id.split("#")
            rows.append({"change_id": it.id, "meeting_date": md, "align_seq": int(seq), "op": it.op,
                         "before_stance": r["before_stance"] if it.before else None,
                         "after_stance": r["after_stance"] if it.after else None,
                         "change_stance": r["change_stance"], "topic": r["topic"],
                         "model": model, "effort": effort})
    return rows


def load(lake, rows: list[dict]) -> int:
    """Land the labels as a source file, then build silver.change_label from it.

    The LLM output is treated like any other upstream source: it lives in the
    landing zone (and is mirrored to the Databricks volume by `ecblab dbx upload`),
    and Silver is rebuilt from it on every lake run, locally or on Databricks.
    """
    from ecblab.lake.silver import CHANGE_LABEL_FILE, build_change_label

    path = Path(lake.landing(*CHANGE_LABEL_FILE))
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        for row in sorted(rows, key=lambda r: r["change_id"]):
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return lake.overwrite(build_change_label(lake), "silver", "change_label")
