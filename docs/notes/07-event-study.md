# Phase 7: Event study

## Question
Does the direction of the wording change (phase 6) explain how the 2-year OIS
rate moves while the statement is read out, beyond the rate decision itself?
And does the *amount* of change explain the *size* of the move?

## Design (fixed before fitting, in `src/ecblab/analysis/event_study.py`)
- **Unit:** ECB policy meeting with a statement and a predecessor; n = 263,
  1999–2025 (meetings with EA-MPD data for both windows).
- **Outcome:** 2-year OIS change in the press-conference window (bp, EA-MPD).
  The statement opens the press conference, so its text is priced here.
- **Controls:** 2-year OIS change in the press-release window (the decision
  surprise, 13:45), staff-projection month, president fixed effects. OLS, HC3 errors.
- **H1, direction:** outcome on `stance_shift` (headline); the three other scores
  are secondary.
- **H2, magnitude:** |outcome| on `change_intensity`; baseline: 1 − word Jaccard
  (Ehrmann & Talmi 2020).
- **Out-of-sample:** expanding window by year from 2008; each year predicted from
  earlier years only; compared with the same model without the text variable.

Run: `ecblab study` → `docs/results/event_study.json`.

## Results
| Test | Coefficient | t | p | n |
|---|---|---|---|---|
| **H1 stance_shift** | **+5.62 bp per unit** | 2.38 | 0.017 | 263 |
| H1 net_hawkishness | +5.10 | 2.29 | 0.022 | 263 |
| H1 net_policy | +0.14 | 1.62 | 0.106 | 263 |
| H1 net_outlook | +0.07 | 2.16 | 0.031 | 263 |
| H2 change_intensity (on \|move\|) | −1.01 | −0.78 | 0.438 | 263 |
| H2 baseline: 1 − Jaccard | −1.59 | −0.75 | 0.454 | 263 |

Size: one standard deviation of `stance_shift` (0.113) ≈ **0.6 bp** in the
conference window, against a typical move of 2.7 bp (mean absolute) and a
standard deviation of 4.2 bp. R² rises from 0.055 to 0.078.

**Out-of-sample (2008–2025, 171 meetings):**
- H1: forecast error falls by 1.1% against the baseline (OOS R² +0.011). On moves of
  1 bp or more, the sign is right 64.5% of the time vs 62.4% without the text.
- H2: change intensity makes forecasts worse (OOS R² −0.11; Jaccard −0.15).

**Robustness (H1):**
| Variant | Coefficient | p |
|---|---|---|
| Without the short 2007-08-02 predecessor | +5.86 | 0.014 |
| Outcome: German 2-year yield | +5.93 | 0.024 |
| Outcome winsorised at 1%/99% | +4.90 | 0.023 |
| Before Nov 2011 (Duisenberg, Trichet) | +11.73 | 0.016 |
| From Nov 2011 (Draghi, Lagarde) | +1.49 | 0.406 |
| Placebo, added after the plan: next meeting's score | +0.75 | 0.738 |

## Reading
1. **Direction carries information, size does not.** A more hawkish rewrite goes
   with higher 2-year rates in the conference window, beyond the decision surprise.
   That the change *amount* says nothing about the move size matches the idea that
   markets price what changed, not how much text changed.
2. **The effect is small.** 0.6 bp per standard deviation, and out of sample it
   adds little: a research signal, not a trading signal.
3. **It is an early-years effect.** Before Nov 2011 the coefficient is twice the
   full-sample value; after, it is not distinguishable from zero. Two candidate
   reasons, not tested here: from 2013 forward guidance and the Q&A carry more of
   the news than the statement, and modern statements change by a few words, so
   there are fewer labelled changes per meeting and more noise.
4. **Multiple scores.** Four scores were tested for H1. With a Bonferroni correction
   (×4) the headline p is 0.07: suggestive, not conclusive.
5. **Placebo.** The next meeting's score does not explain today's move, so the
   result is not a persistent era or trend effect.

## Limits
- n = 263, one market, one window. The labeller agrees with human annotators about
  70% of the time (phase 6), which biases coefficients towards zero.
- The 0.5 sentence-match threshold was not varied: other thresholds would need a new
  labelling run.
- Hiking meetings read slightly dovish in the spot check (phase 6): the score
  captures the outlook text more than the decision.
- **No untouched holdout yet.** Labeller settings were chosen on the validation split and
  the test split was scored once (phase 6). The out-of-sample test above predicts each
  year from earlier years only. But every meeting with EA-MPD data (up to 2025-10-30) was
  used while building the study. The eight 2026 statements are labelled but have no
  intraday reaction in EA-MPD yet: they are the natural holdout once the database is
  updated. The predictions should be frozen before that data arrives.
- **Possible look-ahead in the labeller.** Claude Haiku's training data may include these
  statements and the market commentary that followed them, so a "hawkish" label could
  partly reflect hindsight. This is not tested. A check would compare label quality and
  the stance-move relation for statements published after the model's training cutoff
  with those published before it.
