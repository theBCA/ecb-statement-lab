"""Phase 7: do statement changes explain the rates reaction?

The plan below was written before any model was fitted. It is not changed after
seeing results; anything added later is labelled exploratory in the output.

Unit: one ECB policy meeting with a statement and a predecessor (gold.meeting_reaction).

Outcome: the 2-year OIS move in the press-conference window (bp), from EA-MPD.
The statement is read out at the start of the press conference, so its text is
priced in this window. The press-release window (the rate decision, 13:45) is a
control: it holds the decision surprise, which the text must beat.

H1, direction (headline): y = ois2y_conference_bp on stance_shift, controls:
    ois2y_release_bp, is_projection_month, president fixed effects. OLS, HC3 errors.
    Secondary scores (net_hawkishness, net_policy, net_outlook) are reported with
    the same controls; with four scores, read single p-values with care.
H2, magnitude: |y| on change_intensity, controls |release move|, is_projection_month,
    president FE. Compared with the Ehrmann-Talmi baseline (1 - doc_jaccard).
Out-of-sample: expanding window by calendar year, first test year 2008. Each year
    is predicted by a model fitted on all earlier years. Baseline = the same model
    without the text variable. Reported: out-of-sample R^2 relative to the baseline
    (> 0 = the text helps) and, for H1, the sign hit rate on moves of 1 bp or more.
Robustness: drop pairs whose previous statement is short (2007-08-02); German
    2-year yield (DE2Y) as outcome; winsorised outcome (1%/99%); pre/post Nov 2011.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import pandas as pd
import statsmodels.api as sm

Y = "ois2y_conference_bp"
RELEASE = "ois2y_release_bp"
SCORES = ("stance_shift", "net_hawkishness", "net_policy", "net_outlook")
FIRST_TEST_YEAR = 2008


@dataclass
class Fit:
    name: str
    term: str
    coef: float
    se: float
    t: float
    p: float
    n: int
    r2: float
    r2_base: float

    def row(self) -> dict:
        return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in self.__dict__.items()}


def sample(df: pd.DataFrame, y: str = Y) -> pd.DataFrame:
    d = df[df["stance_shift"].notna() & df[y].notna() & df[RELEASE].notna()].copy()
    d["year"] = pd.to_datetime(d["meeting_date"]).dt.year
    d["abs_y"] = d[y].abs()
    d["abs_release"] = d[RELEASE].abs()
    d["dissimilarity"] = 1 - d["doc_jaccard"]
    d["projection"] = d["is_projection_month"].astype(float)
    return d


def design(d: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    """Regressors + president dummies (first dropped) + constant."""
    fe = pd.get_dummies(d["president"], prefix="pres", drop_first=True, dtype=float)
    return sm.add_constant(pd.concat([d[cols].astype(float), fe], axis=1), has_constant="add")


def fit(d: pd.DataFrame, y: str, term: str, controls: list[str], name: str) -> Fit:
    base = sm.OLS(d[y], design(d, controls)).fit()
    m = sm.OLS(d[y], design(d, controls + [term])).fit(cov_type="HC3")
    return Fit(name, term, float(m.params[term]), float(m.bse[term]), float(m.tvalues[term]),
               float(m.pvalues[term]), int(m.nobs), float(m.rsquared), float(base.rsquared))


def oos(d: pd.DataFrame, y: str, term: str, controls: list[str], first: int = FIRST_TEST_YEAR,
        signed: bool = True) -> dict:
    """Expanding-window forecasts: year t predicted from years < t, with and without `term`."""
    rows = []
    for year in sorted(d["year"].unique()):
        if year < first:
            continue
        train, test = d[d["year"] < year], d[d["year"] == year]
        # Fixed effects for a president not yet seen cannot be estimated: fit and predict
        # on the shared columns only (the constant absorbs the new president).
        for label, cols in (("base", controls), ("text", controls + [term])):
            Xtr, Xte = design(train, cols), design(test, cols)
            Xte = Xte.reindex(columns=Xtr.columns, fill_value=0.0)
            pred = sm.OLS(train[y], Xtr).fit().predict(Xte)
            rows += [{"model": label, "y": yt, "pred": p} for yt, p in zip(test[y], pred, strict=False)]
    r = pd.DataFrame(rows)
    base, text = r[r.model == "base"], r[r.model == "text"]
    sse_b, sse_t = ((base.y - base.pred) ** 2).sum(), ((text.y - text.pred) ** 2).sum()
    out = {"n": len(text), "oos_r2_vs_base": round(1 - sse_t / sse_b, 4)}
    big = text[text.y.abs() >= 1]
    if signed and len(big):
        out["sign_hit_rate"] = round(float((np.sign(big.y) == np.sign(big.pred)).mean()), 3)
        bb = base[base.y.abs() >= 1]
        out["sign_hit_rate_base"] = round(float((np.sign(bb.y) == np.sign(bb.pred)).mean()), 3)
        out["n_sign"] = len(big)
    return out


def winsorise(s: pd.Series, q: float = 0.01) -> pd.Series:
    lo, hi = s.quantile(q), s.quantile(1 - q)
    return s.clip(lo, hi)


def run(df: pd.DataFrame) -> dict:
    d = sample(df)
    ctrl = [RELEASE, "projection"]
    actrl = ["abs_release", "projection"]
    res: dict = {"n": len(d), "years": [int(d.year.min()), int(d.year.max())]}

    res["h1"] = [fit(d, Y, s, ctrl, f"H1 {s}").row() for s in SCORES]
    res["h2"] = [fit(d, "abs_y", t, actrl, f"H2 {t}").row() for t in ("change_intensity", "dissimilarity")]
    res["oos"] = {
        "h1_stance_shift": oos(d, Y, "stance_shift", ctrl),
        "h2_change_intensity": oos(d, "abs_y", "change_intensity", actrl, signed=False),
        "h2_dissimilarity": oos(d, "abs_y", "dissimilarity", actrl, signed=False),
    }

    rob = []
    long_prev = d[~d["prev_statement_is_short"].astype(bool)]
    rob.append(fit(long_prev, Y, "stance_shift", ctrl, "H1 without short previous statement").row())
    de = sample(df, "de2y_conference_bp")
    rob.append(fit(de, "de2y_conference_bp", "stance_shift", ctrl, "H1 outcome DE2Y").row())
    w = d.assign(y_w=winsorise(d[Y]))
    rob.append(fit(w, "y_w", "stance_shift", ctrl, "H1 winsorised 1%").row())
    split = pd.Timestamp("2011-11-01")
    early = d[pd.to_datetime(d.meeting_date) < split]
    late = d[pd.to_datetime(d.meeting_date) >= split]
    rob.append(fit(early, Y, "stance_shift", ctrl, "H1 before Nov 2011").row())
    rob.append(fit(late, Y, "stance_shift", ctrl, "H1 from Nov 2011").row())
    rob.append(fit(early, "abs_y", "change_intensity", actrl, "H2 before Nov 2011").row())
    rob.append(fit(late, "abs_y", "change_intensity", actrl, "H2 from Nov 2011").row())
    res["robustness"] = rob

    # Exploratory (added after the plan): placebo. The NEXT meeting's stance shift
    # cannot move today's market; a "significant" placebo would mean the main result
    # picks up something persistent (an era, a trend), not the statement.
    nxt = d.sort_values("meeting_date").assign(placebo=lambda x: x["stance_shift"].shift(-1)).dropna(subset=["placebo"])
    res["exploratory"] = [fit(nxt, Y, "placebo", ctrl, "Placebo: next meeting's stance_shift").row()]
    res["sd"] = {"stance_shift": round(float(d.stance_shift.std()), 4), Y: round(float(d[Y].std()), 3)}
    return res


def effect_in_bp(coef: float, sd: float) -> float:
    """Move in bp for a one-standard-deviation change of the score."""
    return coef * sd if not math.isnan(coef) else float("nan")
