"""Long-maturity study on synthetic meetings: a planted post-2011 10y effect is confirmed, nothing else."""
import numpy as np
import pandas as pd

from ecblab.analysis.maturity_study import run


def meetings(n=300, seed=3):
    rng = np.random.default_rng(seed)
    dates = pd.date_range("1999-12-02", periods=n, freq="32D")
    post = dates >= "2011-11-01"
    shift, qa = rng.normal(0, 0.12, n), rng.normal(0, 0.15, n)
    noise = lambda s=2.0: rng.normal(0, s, n)  # noqa: E731
    df = pd.DataFrame({
        "meeting_date": dates.date, "president": np.where(post, "B", "A"),
        "stance_shift": shift, "qa_net": qa, "qa_net_prev": np.r_[np.nan, qa[:-1]],
        "ois2y_release_bp": noise(), "doc_jaccard": 0.5, "is_projection_month": dates.month.isin([3, 6, 9, 12]),
        "de5y_conference_bp": noise(), "de5y_release_bp": noise(),
        "de10y_conference_bp": 20 * shift * post + noise(), "de10y_release_bp": noise(),
        "ois5y_conference_bp": noise(), "ois5y_release_bp": noise(),
        "ois10y_conference_bp": noise(), "ois10y_release_bp": noise(),
    })
    return df


def test_planted_effect_is_the_only_confirmed_one():
    r = run(meetings())
    got = {f["name"]: f["decision"] for f in r["confirmatory"]}
    assert got["DE10Y stance_shift, from Nov 2011"] == "confirmed"
    assert sum(v == "confirmed" for v in got.values()) == 1
