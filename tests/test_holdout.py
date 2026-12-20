"""Holdout: freeze never sees outcomes, evaluation detects re-labelling, criteria scored."""
import numpy as np
import pandas as pd
import pytest

from ecblab.analysis import holdout


def data(n_train=120, n_hold=9, effect=8.0, seed=3):
    rng = np.random.default_rng(seed)
    dates = pd.date_range("2010-01-07", periods=n_train + n_hold, freq="42D").date
    s = rng.normal(0, 0.12, len(dates))
    ois = effect * s + rng.normal(0, 2, len(dates))
    daily = effect * s + rng.normal(0, 3, len(dates))
    reaction = pd.DataFrame({"meeting_date": dates, "president": "P",
                             "is_projection_month": [i % 2 == 0 for i in range(len(dates))],
                             "ois2y_conference_bp": ois, "aaa2y_daily_bp": daily})
    reaction.loc[n_train:, "ois2y_conference_bp"] = np.nan  # holdout: no intraday data yet
    stance = pd.DataFrame({"meeting_date": dates, "stance_shift": s})
    changes = pd.DataFrame({"meeting_date": np.repeat(dates, 2), "align_seq": [1, 2] * len(dates), "op": "added",
                            "before_stance": None, "after_stance": "hawkish", "change_stance": "hawkish", "topic": "inflation"})
    return reaction, stance, changes, ois


def test_freeze_reads_no_outcome():
    reaction, stance, changes, _ = data()
    poisoned = reaction.copy()
    poisoned.loc[120:, "aaa2y_daily_bp"] = 1e9  # if freeze used holdout outcomes, predictions would change
    a = holdout.freeze(reaction, stance, changes, "t")
    b = holdout.freeze(poisoned, stance, changes, "t")
    assert len(a["meetings"]) == 9
    assert a["models"]["daily"]["pred_text"] == b["models"]["daily"]["pred_text"]


def test_evaluate_scores_frozen_predictions_and_detects_relabelling():
    reaction, stance, changes, ois = data()
    frozen = holdout.freeze(reaction, stance, changes, "t")
    later = reaction.copy()
    later["ois2y_conference_bp"] = ois  # EA-MPD update arrives
    res = holdout.evaluate(frozen, later, stance, changes, "intraday")
    assert res["n"] == 9 and res["criteria_met"]["direction"]
    relabelled = changes.copy()
    relabelled.loc[relabelled.index[-1], "change_stance"] = "dovish"
    with pytest.raises(ValueError, match="labels changed"):
        holdout.evaluate(frozen, later, stance, relabelled, "intraday")


def test_binomial():
    assert holdout.binom_p_one_sided(8, 9) == pytest.approx(10 / 512)
