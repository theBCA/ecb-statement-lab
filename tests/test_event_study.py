"""Event study on synthetic meetings: the planted effect is found, noise is not."""
import numpy as np
import pandas as pd
import pytest

from ecblab.analysis.event_study import fit, oos, run, sample


def meetings(n=240, effect=8.0, seed=1):
    rng = np.random.default_rng(seed)
    dates = pd.date_range("1999-01-07", periods=n, freq="35D")
    shift = rng.normal(0, 0.12, n)
    release = rng.normal(0, 2.5, n)
    return pd.DataFrame({
        "meeting_date": dates.date, "president": np.where(dates.year < 2011, "A", "B"),
        "stance_shift": shift, "net_hawkishness": shift + rng.normal(0, 0.05, n),
        "net_policy": rng.integers(-5, 6, n), "net_outlook": rng.integers(-10, 11, n),
        "ois2y_release_bp": release, "ois2y_conference_bp": effect * shift + rng.normal(0, 2, n),
        "de2y_conference_bp": effect * shift + rng.normal(0, 2, n),
        "change_intensity": rng.uniform(0.2, 1, n), "doc_jaccard": rng.uniform(0.3, 0.9, n),
        "is_projection_month": dates.month.isin([3, 6, 9, 12]), "prev_statement_is_short": False,
    })


def test_planted_effect_is_recovered_and_noise_is_not():
    d = sample(meetings())
    f = fit(d, "ois2y_conference_bp", "stance_shift", ["ois2y_release_bp", "projection"], "x")
    assert f.p < 0.01 and f.coef == pytest.approx(8.0, abs=2.0)
    g = fit(d, "abs_y", "change_intensity", ["abs_release", "projection"], "y")
    assert g.p > 0.05


def test_out_of_sample_uses_only_past_years_and_beats_the_baseline_when_signal_exists():
    d = sample(meetings())
    r = oos(d, "ois2y_conference_bp", "stance_shift", ["ois2y_release_bp", "projection"])
    assert r["n"] == (d.year >= 2008).sum()
    assert r["oos_r2_vs_base"] > 0 and r["sign_hit_rate"] > r["sign_hit_rate_base"]
    none = sample(meetings(effect=0.0))
    assert oos(none, "ois2y_conference_bp", "stance_shift", ["ois2y_release_bp", "projection"])["oos_r2_vs_base"] < 0.02


def test_run_reports_every_block():
    r = run(meetings())
    assert {"h1", "h2", "oos", "robustness", "exploratory"} <= r.keys()
    assert len(r["h1"]) == 4 and r["exploratory"][0]["p"] > 0.01
