"""Measure the labeller against human labels before trusting it.

Reference data: gtfintechlab/european_central_bank (Shah, Sukhani, Pardawala
et al. 2025, "Words That Unite The World"): 1,000 sentences from ECB meeting
accounts 2015-2024, stance labelled by human annotators, with fixed
train/val/test splits. Licence CC BY-NC-SA 4.0, so it is downloaded, never
committed.

Protocol: prompts and settings are compared on `val`; `test` is scored once
per final configuration. Each reference sentence is sent as an "added" item,
so the model's `after_stance` is its sentence-level stance.

Caveat: accounts (minutes) are not statements. Similar language, different
genre: the score is evidence, not proof. The decisive test is phase 7.
"""
from __future__ import annotations

import urllib.request
from collections import Counter
from pathlib import Path

from ecblab.llm.label import SENTENCE_STANCES, Item

HF = "https://huggingface.co/datasets/gtfintechlab/european_central_bank/resolve/main/5768/{split}-00000-of-00001.parquet"
SPLITS = ("train", "val", "test")


def download(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    for split in SPLITS:
        dest = root / f"{split}.parquet"
        if not dest.exists():
            urllib.request.urlretrieve(HF.format(split=split), dest)


def load(root: Path, split: str) -> list[tuple[Item, str]]:
    import pyarrow.parquet as pq

    table = pq.read_table(root / f"{split}.parquet").to_pylist()
    return [(Item(id=f"{split}-{i:04d}", op="added", before=None, after=r["sentences"]), r["stance_label"])
            for i, r in enumerate(table)]


def metrics(gold: list[str], pred: list[str], labels: tuple[str, ...] = SENTENCE_STANCES) -> dict:
    n = len(gold)
    acc = sum(g == p for g, p in zip(gold, pred, strict=False)) / n
    f1s = {}
    for lab in labels:
        tp = sum(g == lab and p == lab for g, p in zip(gold, pred, strict=False))
        fp = sum(g != lab and p == lab for g, p in zip(gold, pred, strict=False))
        fn = sum(g == lab and p != lab for g, p in zip(gold, pred, strict=False))
        prec = tp / (tp + fp) if tp + fp else 0.0
        rec = tp / (tp + fn) if tp + fn else 0.0
        f1s[lab] = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    present = [lab for lab in labels if lab in gold]
    # Cohen's kappa: agreement corrected for chance.
    pg, pp = Counter(gold), Counter(pred)
    pe = sum(pg[lab] * pp[lab] for lab in labels) / (n * n)
    kappa = (acc - pe) / (1 - pe) if pe < 1 else 0.0
    confusion = {g: {p: sum(gg == g and pr == p for gg, pr in zip(gold, pred, strict=False)) for p in labels} for g in labels}
    return {"n": n, "accuracy": acc, "macro_f1": sum(f1s[lab] for lab in present) / len(present),
            "kappa": kappa, "f1": f1s, "confusion": confusion}


def three_class(labels: list[str]) -> list[str]:
    """Hawkish / dovish / other: the distinction the event study uses."""
    return [lab if lab in ("hawkish", "dovish") else "neutral" for lab in labels]
