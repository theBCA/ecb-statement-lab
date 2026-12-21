# Text scores and the long end of the curve

## Plan (written and committed before any long-maturity regression was run)

**Motivation.** After November 2011, neither the statement score (phase 7) nor the Q&A
score (note 11) explains the 2y OIS move in the press-conference window. Altavilla,
Brugnolini, Gürkaynak, Motto and Ragusa (2019, *Measuring euro area monetary policy*,
JME; ECB WP 2281) find that the conference window is driven by forward-guidance and QE
factors, and that these move the long end of the yield curve. The 2y rate may simply be
the wrong place to look in that period.

**Data.** EA-MPD, press-conference window, German Bund yields:
- `de5y_conference_bp` and `de10y_conference_bp` are the outcomes.
- `de5y_release_bp` and `de10y_release_bp` are the matching release-window moves, used
  as controls.

DE yields are used because they cover every meeting. OIS 5y and 10y start later and
are a robustness check. Italian and Spanish yields are left out: their moves mix in
sovereign risk.

**Sample.** Meetings from 2011-11-01 to 2025-10-30 that have both text scores. This is
training data only: the 2026 meetings stay out.

**Model.** For each outcome Y in {DE5Y, DE10Y}, OLS with HC3 errors:

`Y = stance_shift + qa_net + qa_net_prev + Y_release + projection + president FE`

**Tests.** Four confirmatory tests: {stance_shift, qa_net} × {DE5Y, DE10Y}.
- *Hypothesis:* each coefficient is positive.
- The Bonferroni threshold is p < 0.0125 (0.05 / 4).

**Out-of-sample.** Expanding window by year, test years 2012 to 2025.
- Training uses all earlier meetings, from 1999.
- The baseline is the same model without the tested term.
- Reported: OOS R² vs that baseline, computed on the test years only.

**Decision rule, per (outcome, score).**
- **Confirmed:** coefficient > 0, p < 0.0125 *and* OOS R² > 0.
- **Suggestive:** coefficient > 0 and p < 0.05 without the rest.
- **Not confirmed:** otherwise.

**Secondary (reported, not used for the decision).**
- The same four tests on the full 1999–2025 sample.
- The same model with OIS 5y and 10y as outcomes, post-2011, where they exist.
- The 2y OIS result post-2011 for comparison.

**Holdout.** If anything is confirmed, its 2026 intraday predictions are frozen and
pushed before EA-MPD covers 2026, as in `holdout_2026.json`.

Any test added after seeing results is labelled exploratory.
