# Holdout: the 2026 meetings

## Why
Phase 7 used every meeting that has EA-MPD intraday data (up to 2025-10-30), so its
out-of-sample test was still built on data seen while designing the study. The nine
statements from 2025-12-18 to 2026-12-17 are labelled but were never part of it: EA-MPD
does not cover them yet. That makes them a real holdout.

## Protocol
1. `ecblab holdout freeze` fits two models on the training meetings:
   - primary: 2y OIS, press-conference window;
   - secondary: daily change in the 2y AAA euro-area yield on the meeting day.

   Each model is `outcome ~ stance_shift + projection month + president FE`, with a
   baseline that drops `stance_shift`. The freeze then writes, for each holdout meeting,
   its inputs, a hash of its LLM labels and the predictions. It reads no holdout outcome;
   a test proves that changing the outcomes does not change the predictions.
2. The file was committed (`f4c43ad`) and pushed before any outcome was looked at. GitHub
   recorded the push at 2026-12-20T18:12:52Z.
3. `ecblab holdout eval` scores the frozen predictions and never refits. If any meeting's
   labels changed after the freeze, its hash no longer matches and the evaluation refuses
   to run.

**Success criteria, written into the frozen file:**
- slope of realised on predicted > 0;
- MSE below the baseline;
- sign hit rate on moves ≥ 1 bp, with a binomial p-value.

With 9 meetings the test can contradict phase 7 far more easily than confirm it:
8 of 9 sign hits are needed for p < 0.05.

**Disclosed:** the first freeze attempt was discarded and redone, before any outcome had
been viewed. Its dates were timestamps, the daily model had an all-zero fixed-effect
column (the daily series starts after Duisenberg), and `code_commit` pointed at the
commit before the code. The predictions were identical.

## Training fit (before the holdout)
| Outcome | n | Window | stance_shift coef | p (HC3) |
|---|---|---|---|---|
| 2y OIS, conference window | 263 | 1999-12 → 2025-10 | +5.58 bp | 0.019 |
| 2y AAA yield, daily | 208 | 2004-10 → 2025-10 | +7.61 bp | 0.014 |

## Secondary result: daily 2y AAA yield (evaluated 2026-12-20)
| Criterion | Result | Met |
|---|---|---|
| Slope of realised on predicted | +1.52 | yes |
| MSE vs baseline (OOS R²) | +0.038 | yes |
| Sign hits, \|move\| ≥ 1 bp | 5/7 (baseline also 5/7), p = 0.23 | no |

| Meeting | stance_shift | Predicted | Realised | |
|---|---|---|---|---|
| 2025-12-18 | +0.19 | +3.8 | −0.2 | (< 1 bp, not scored) |
| 2026-02-05 | −0.06 | −1.1 | −0.4 | (< 1 bp, not scored) |
| 2026-03-19 | +0.06 | +2.8 | +6.3 | hit |
| 2026-04-30 | −0.01 | −0.8 | −5.9 | hit |
| 2026-06-11 | +0.06 | +2.8 | −2.7 | miss |
| 2026-07-23 | −0.07 | −1.2 | +3.9 | miss |
| 2026-09-10 | +0.14 | +3.4 | +12.4 | hit |
| 2026-10-29 | −0.14 | −1.7 | −5.2 | hit |
| 2026-12-17 | −0.02 | +2.1 | +10.2 | hit |

**Reading:** consistent with phase 7, not a confirmation.
- The text model points the right way: larger predicted moves go with larger realised
  moves, and its errors are slightly smaller than the baseline's.
- On sign alone it adds nothing. The baseline, driven mostly by the projection-month
  effect, gets the same 5 of 7.
- The daily outcome holds the whole day's news, so it is a weak test of a
  press-conference effect.

## Primary result: 2y OIS, conference window
Pending. EA-MPD does not yet cover 2026. When it does: rebuild the lake and the
snapshot, then run `ecblab holdout eval --outcome intraday`. The frozen predictions and
label hashes stay as pushed.

## Look-ahead
The 2026 statements are also the cleanest check of the labeller's look-ahead risk
(phase 7 limits), but only for statements published after the labelling model's training
cutoff. That cutoff is not established here, so the holdout bounds the risk only
partly.
