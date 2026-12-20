"""Pre-registered holdout test on meetings the event study never saw.

`freeze` fits the models on the training meetings (every meeting with an EA-MPD
intraday reaction) and writes, for each holdout meeting, the inputs, a hash of its
LLM labels and the predicted moves to docs/results/holdout_2026.json. It reads no
holdout outcome. The file is committed and pushed before any outcome is looked at:
the Git history is the timestamp.

`evaluate` reads the frozen file and the realised moves and scores the frozen
predictions. It never refits, so nothing can be tuned to the holdout.

Outcomes:
  intraday (primary)   2y OIS, press-conference window (EA-MPD), once EA-MPD covers 2026
  daily (secondary)    2y AAA euro-area yield, daily change on the meeting day (ECB curve);
                       noisier, because it holds the whole day's news

Models (OLS): outcome ~ stance_shift + projection month + president FE; baseline the
same without stance_shift. The decision-surprise control of phase 7 is left out
because the release-window move is unknown for the holdout at freeze time (in the
training data it is uncorrelated with stance_shift: Spearman 0.00).
"""
from __future__ import annotations

import hashlib
import math
import subprocess
from datetime import UTC, datetime
from math import comb

import pandas as pd
import statsmodels.api as sm

OUTCOMES = {"intraday": "ois2y_conference_bp", "daily": "aaa2y_daily_bp"}
INPUTS = ["meeting_date", "president", "stance_shift", "projection"]
MIN_MOVE_BP = 1.0  # sign hits are scored only on moves of at least this size

CRITERIA = """Decided before any holdout outcome was seen.
1. Direction: slope of realised move on predicted move across holdout meetings > 0.
2. Accuracy: text model MSE below baseline MSE (out-of-sample R2 vs baseline > 0).
3. Sign: hit rate on meetings with |move| >= 1 bp, with a one-sided binomial p-value vs 50%.
The holdout is small (9 meetings), so it can contradict phase 7 (wrong-sign slope, worse
than baseline) far more easily than confirm it: 8 of 9 sign hits are needed for p < 0.05.
A result in line with phase 7 is reported as 'consistent', not as confirmation."""


def _design(d: pd.DataFrame, cols: list[str], presidents: list[str]) -> pd.DataFrame:
    X = d[cols].astype(float).copy()
    for p in presidents[1:]:  # first president is the reference level
        X[f"pres_{p}"] = (d["president"] == p).astype(float)
    return sm.add_constant(X, has_constant="add")


def label_hash(changes: pd.DataFrame) -> str:
    """Fingerprint of a meeting's labels: re-labelling after the freeze would change it."""
    cols = ["align_seq", "op", "before_stance", "after_stance", "change_stance", "topic"]
    rows = changes.sort_values("align_seq")[cols].apply(lambda col: col.map(str)).agg("|".join, axis=1)
    return hashlib.sha256("\n".join(rows).encode()).hexdigest()[:16]


def split(reaction: pd.DataFrame, stance: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    d = reaction.drop(columns=[c for c in ("stance_shift",) if c in reaction]).merge(
        stance[["meeting_date", "stance_shift"]], on="meeting_date")
    d = d[d["stance_shift"].notna()].copy()
    d["meeting_date"] = pd.to_datetime(d["meeting_date"]).dt.date.astype(str)
    d = d.sort_values("meeting_date")
    d["projection"] = d["is_projection_month"].astype(float)
    train = d[d[OUTCOMES["intraday"]].notna()]
    hold = d[d[OUTCOMES["intraday"]].isna() & (d["meeting_date"] > train["meeting_date"].max())]
    return train, hold[INPUTS]  # holdout: inputs only, no outcome columns leave this function


def freeze(reaction: pd.DataFrame, stance: pd.DataFrame, changes: pd.DataFrame, snapshot_built_at: str) -> dict:
    train, hold = split(reaction, stance)
    models = {}
    for name, y in OUTCOMES.items():
        t = train[train[y].notna()]
        # Fixed effects only for presidents present in this model's training window
        # (the daily series starts in 2004, after Duisenberg): no all-zero columns.
        presidents = sorted(t["president"].unique())
        if set(hold["president"]) - set(presidents):
            raise ValueError(f"holdout has a president unseen in the {name} training data")
        text = sm.OLS(t[y], _design(t, ["stance_shift", "projection"], presidents)).fit(cov_type="HC3")
        base = sm.OLS(t[y], _design(t, ["projection"], presidents)).fit()
        Xh_t = _design(hold, ["stance_shift", "projection"], presidents)
        Xh_b = _design(hold, ["projection"], presidents)
        models[name] = {
            "outcome": y, "n_train": int(text.nobs),
            "train_window": [str(t["meeting_date"].min()), str(t["meeting_date"].max())],
            "coef_stance_shift": round(float(text.params["stance_shift"]), 4),
            "p_stance_shift": round(float(text.pvalues["stance_shift"]), 4),
            "params_text": {k: round(float(v), 6) for k, v in text.params.items()},
            "params_base": {k: round(float(v), 6) for k, v in base.params.items()},
            "pred_text": [round(float(v), 4) for v in text.predict(Xh_t)],
            "pred_base": [round(float(v), 4) for v in base.predict(Xh_b)],
        }
    meetings = []
    for _, r in hold.iterrows():
        ch = changes[pd.to_datetime(changes["meeting_date"]).dt.date.astype(str) == r["meeting_date"]]
        meetings.append({"meeting_date": str(r["meeting_date"]), "president": r["president"],
                         "stance_shift": round(float(r["stance_shift"]), 4), "projection": bool(r["projection"]),
                         "n_labels": len(ch), "label_hash": label_hash(ch)})
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    except OSError:
        commit = None
    return {"frozen_at": datetime.now(UTC).isoformat(timespec="seconds"), "code_commit": commit,
            "snapshot_built_at": snapshot_built_at, "criteria": CRITERIA, "min_move_bp": MIN_MOVE_BP,
            "meetings": meetings, "models": models}


def binom_p_one_sided(k: int, n: int) -> float:
    return sum(comb(n, i) for i in range(k, n + 1)) / 2**n


def evaluate(frozen: dict, reaction: pd.DataFrame, stance: pd.DataFrame, changes: pd.DataFrame,
             outcome: str) -> dict:
    m = frozen["models"][outcome]
    y_col = m["outcome"]
    actual = reaction.set_index(pd.to_datetime(reaction["meeting_date"]).dt.date.astype(str))[y_col]
    rows, tampered = [], []
    for i, mt in enumerate(frozen["meetings"]):
        d = mt["meeting_date"]
        ch = changes[pd.to_datetime(changes["meeting_date"]).dt.date.astype(str) == d]
        if label_hash(ch) != mt["label_hash"]:
            tampered.append(d)
        y = actual.get(d)
        if y is None or (isinstance(y, float) and math.isnan(y)):
            continue
        rows.append({"meeting_date": d, "actual": float(y), "pred_text": m["pred_text"][i], "pred_base": m["pred_base"][i]})
    if tampered:
        raise ValueError(f"labels changed since the freeze for {tampered}: the holdout is no longer valid")
    r = pd.DataFrame(rows)
    out = {"outcome": y_col, "n": len(r), "frozen_at": frozen["frozen_at"], "rows": rows}
    if len(r) < 3:
        out["status"] = "not enough realised outcomes yet"
        return out
    sse_t = float(((r.actual - r.pred_text) ** 2).sum())
    sse_b = float(((r.actual - r.pred_base) ** 2).sum())
    slope = float(sm.OLS(r.actual, sm.add_constant(r.pred_text)).fit().params.iloc[1])
    big = r[r.actual.abs() >= frozen["min_move_bp"]]
    hits = int(((big.actual > 0) == (big.pred_text > 0)).sum())
    hits_b = int(((big.actual > 0) == (big.pred_base > 0)).sum())
    out.update({
        "slope_actual_on_pred": round(slope, 3),
        "oos_r2_vs_base": round(1 - sse_t / sse_b, 4) if sse_b else None,
        "sign_hits": f"{hits}/{len(big)}", "sign_hits_base": f"{hits_b}/{len(big)}",
        "sign_p_one_sided": round(binom_p_one_sided(hits, len(big)), 3) if len(big) else None,
        "criteria_met": {"direction": slope > 0, "accuracy": sse_t < sse_b,
                         "sign_p_lt_0.05": bool(len(big) and binom_p_one_sided(hits, len(big)) < 0.05)},
    })
    return out
