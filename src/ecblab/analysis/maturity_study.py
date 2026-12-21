"""Pre-registered long-maturity test (docs/notes/12-longer-maturities.md). Training data only."""
from __future__ import annotations

import pandas as pd

from ecblab.analysis.event_study import fit, oos, sample

OUTCOMES = {"DE5Y": ("de5y_conference_bp", "de5y_release_bp"),
            "DE10Y": ("de10y_conference_bp", "de10y_release_bp")}
SECONDARY = {"OIS5Y": ("ois5y_conference_bp", "ois5y_release_bp"),
             "OIS10Y": ("ois10y_conference_bp", "ois10y_release_bp")}
TERMS = ["stance_shift", "qa_net"]
POST = pd.Timestamp("2011-11-01")
TRAIN_END = pd.Timestamp("2025-10-30")
ALPHA = 0.05 / 4


def _data(df: pd.DataFrame, y: str, rel: str) -> pd.DataFrame:
    d = sample(df, y)
    d = d[(pd.to_datetime(d["meeting_date"]) <= TRAIN_END) & d[rel].notna()
          & d["qa_net"].notna() & d["qa_net_prev"].notna()]
    return d.copy()


def _controls(term: str, rel: str) -> list[str]:
    other = [t for t in TERMS if t != term]
    return other + ["qa_net_prev", rel, "projection"]


def run(df: pd.DataFrame) -> dict:
    res: dict = {"confirmatory": [], "secondary": []}
    for label, (y, rel) in OUTCOMES.items():
        full = _data(df, y, rel)
        post = full[pd.to_datetime(full["meeting_date"]) >= POST]
        for term in TERMS:
            ctrl = _controls(term, rel)
            f = fit(post, y, term, ctrl, f"{label} {term}, from Nov 2011").row()
            o = oos(full, y, term, ctrl, first=2012)
            decision = ("confirmed" if f["coef"] > 0 and f["p"] < ALPHA and o["oos_r2_vs_base"] > 0
                        else "suggestive" if f["coef"] > 0 and f["p"] < 0.05 else "not confirmed")
            res["confirmatory"].append({**f, "oos": o, "decision": decision})
            res["secondary"].append(fit(full, y, term, ctrl, f"{label} {term}, full sample").row())
    for label, (y, rel) in SECONDARY.items():
        d = _data(df, y, rel)
        d = d[pd.to_datetime(d["meeting_date"]) >= POST]
        for term in TERMS:
            res["secondary"].append(fit(d, y, term, _controls(term, rel), f"{label} {term}, from Nov 2011").row())
    res["n_post"] = len(post)
    return res
