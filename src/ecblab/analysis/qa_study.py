"""Pre-registered Q&A stance test (docs/notes/11-qa-stance.md). Training data only.

The plan was committed before any answer sentence was labelled; this module runs it
as written. Anything beyond it is returned under "exploratory".
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import statsmodels.api as sm

from ecblab.analysis.event_study import FIRST_TEST_YEAR, RELEASE, Y, design, fit, sample

QA = ["qa_net", "qa_net_prev"]
BASE = ["stance_shift", RELEASE, "projection"]  # the phase 7 model
POST = pd.Timestamp("2011-11-01")
TRAIN_END = pd.Timestamp("2025-10-30")


def qa_sample(df: pd.DataFrame, y: str = Y) -> pd.DataFrame:
    d = sample(df, y)
    d = d[pd.to_datetime(d["meeting_date"]) <= TRAIN_END]
    return d[d["qa_net"].notna() & d["qa_net_prev"].notna()].copy()


def oos_vs_phase7(d: pd.DataFrame, y: str = Y, first: int = FIRST_TEST_YEAR) -> dict:
    """Expanding window by year; baseline = phase 7 model, text = baseline + Q&A terms."""
    rows = []
    for year in sorted(d["year"].unique()):
        if year < first:
            continue
        train, test = d[d["year"] < year], d[d["year"] == year]
        for label, cols in (("base", BASE), ("qa", BASE + QA)):
            Xtr = design(train, cols)
            Xte = design(test, cols).reindex(columns=Xtr.columns, fill_value=0.0)
            pred = sm.OLS(train[y], Xtr).fit().predict(Xte)
            rows += [{"model": label, "y": a, "pred": p} for a, p in zip(test[y], pred, strict=True)]
    r = pd.DataFrame(rows)
    b, q = r[r.model == "base"], r[r.model == "qa"]
    out = {"n": len(q), "oos_r2_vs_phase7": round(1 - ((q.y - q.pred) ** 2).sum() / ((b.y - b.pred) ** 2).sum(), 4)}
    big_q, big_b = q[q.y.abs() >= 1], b[b.y.abs() >= 1]
    out["sign_hit_rate"] = round(float((np.sign(big_q.y) == np.sign(big_q.pred)).mean()), 3)
    out["sign_hit_rate_phase7"] = round(float((np.sign(big_b.y) == np.sign(big_b.pred)).mean()), 3)
    out["n_sign"] = len(big_q)
    return out


def run(df: pd.DataFrame) -> dict:
    d = qa_sample(df)
    post = d[pd.to_datetime(d["meeting_date"]) >= POST]
    ctrl = ["qa_net_prev"] + BASE
    res = {"n": len(d), "window": [str(d["meeting_date"].min()), str(d["meeting_date"].max())],
           "sd_qa_net": round(float(d["qa_net"].std()), 4)}
    res["h3"] = fit(d, Y, "qa_net", ctrl, "H3 qa_net, full sample").row()
    res["h3b"] = fit(post, Y, "qa_net", ctrl, "H3b qa_net, from Nov 2011").row()
    res["oos"] = oos_vs_phase7(d)

    de = qa_sample(df, "de2y_conference_bp")
    pol = d[d["qa_net_policy"].notna()]
    res["robustness"] = [
        fit(de, "de2y_conference_bp", "qa_net", ctrl, "H3 outcome DE2Y").row(),
        fit(pol, Y, "qa_net_policy", ctrl, "H3 policy-topic qa_net").row(),
        fit(d, Y, "qa_net", BASE, "H3 without qa_net_prev").row(),
        fit(post, Y, "qa_net", BASE, "H3b without qa_net_prev").row(),
    ]
    h3, h3b = res["h3"], res["h3b"]
    positive = any(f["coef"] > 0 and f["p"] < 0.05 for f in (h3, h3b))
    res["decision"] = (
        "contradicted" if (h3["coef"] < 0 and h3["p"] < 0.05) or (h3b["coef"] < 0 and h3b["p"] < 0.05)
        else "adds information" if positive and res["oos"]["oos_r2_vs_phase7"] > 0
        else "not confirmed"
    )
    return res
