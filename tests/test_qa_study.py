"""Q&A study on synthetic meetings: a planted Q&A effect after 2011 is found and judged."""
import numpy as np
import pandas as pd

from ecblab.analysis.qa_study import run


def meetings(n=260, qa_effect=10.0, seed=5):
    rng = np.random.default_rng(seed)
    dates = pd.date_range("2000-01-06", periods=n, freq="35D")
    qa = rng.normal(0, 0.15, n)
    shift = rng.normal(0, 0.12, n)
    post = dates >= "2011-11-01"
    y = 6 * shift * ~post + qa_effect * qa * post + rng.normal(0, 2, n)
    return pd.DataFrame({
        "meeting_date": dates.date, "president": np.where(post, "B", "A"),
        "stance_shift": shift, "qa_net": qa, "qa_net_prev": np.r_[np.nan, qa[:-1]], "qa_net_policy": qa,
        "ois2y_release_bp": rng.normal(0, 2.5, n), "ois2y_conference_bp": y, "de2y_conference_bp": y + rng.normal(0, 1, n),
        "change_intensity": 0.5, "doc_jaccard": 0.5, "is_projection_month": dates.month.isin([3, 6, 9, 12]),
        "prev_statement_is_short": False,
    })


def test_planted_post_2011_qa_effect_is_found():
    r = run(meetings())
    assert r["h3b"]["coef"] > 5 and r["h3b"]["p"] < 0.01
    assert r["oos"]["oos_r2_vs_phase7"] > 0
    assert r["decision"] == "adds information"


def test_no_effect_is_not_confirmed():
    assert run(meetings(qa_effect=0.0))["decision"] in ("not confirmed",)
