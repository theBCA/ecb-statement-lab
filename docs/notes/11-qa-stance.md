# Press-conference Q&A stance

## Plan (written and committed before any Q&A sentence was labelled)

**Motivation.** In phase 7 the statement score explains the 2y OIS conference move before
November 2011 but not after. One explanation: since forward guidance became the main tool,
the news is in the President's answers, not the prepared text. The Q&A transcripts were
parsed but never used.

**Data.** `silver.qa_sentences`: 56,721 sentences (40,323 answers) from 275 transcripts, each tagged
`question` (journalist) or `answer` (ECB).
- Roles come from the transcript layout: `Question:` / `<Name>:` labels with
  continuation paragraphs in the early years, and bold question paragraphs later.
- A random sample of 14 paragraphs from all eras was checked by hand: 14 correct.
- Only `answer` sentences are labelled. A question's tone belongs to the journalist.

**Labeller.** The phase 6 labeller, unchanged: prompt v1, Claude Haiku 5.5, effort low.
Each answer sentence goes in as a single "added" sentence, and its `after_stance` is used.
This is the same setup validated on the human-annotated ECB sentences (3-class accuracy
0.69, κ 0.52). Those sentences come from meeting accounts, not spoken answers: a domain
shift that is noted, not measured.

**Score.**
`qa_net = (hawkish − dovish) / labelled answer sentences`, one value per meeting.
`qa_net_prev` is the same score for the previous meeting with a transcript.

**Tests.** Training data only: meetings with EA-MPD data, up to 2025-10-30. Each
regression uses OLS with HC3 errors.

- **H3, headline.** The 2y OIS conference move regressed on
  `qa_net + qa_net_prev + stance_shift + ois2y_release_bp + projection + president FE`.
  - *Hypothesis:* the coefficient on `qa_net` is positive.
  - `qa_net_prev` is in the model so `qa_net` measures the change in tone, not a
    president's persistent style.
- **H3b, the motivating test.** The same model on meetings from November 2011 on.
  Reported alongside the full sample whatever the outcome.
- **Out-of-sample.** Expanding window by year from 2008. The baseline is the phase 7
  model (with `stance_shift`, without the Q&A terms). Reported: OOS R² vs that baseline,
  and the sign hit rate on moves of at least 1 bp.
- **Robustness.**
  - German 2y yield as the outcome.
  - `qa_net` built from policy topics only (policy_rates, forward_guidance,
    balance_sheet).
  - Without `qa_net_prev`.
- **2026 holdout.** Intraday predictions from the H3 model are frozen and pushed before
  EA-MPD covers 2026, exactly like `holdout_2026.json`. The daily 2026 holdout is
  already spent, because its outcomes were seen on 2026-12-20, so it is not used to
  judge this model.

**Decision rule.**
- **Q&A adds information:** H3 or H3b has a positive coefficient with p < 0.05, *and*
  the OOS R² vs baseline is above 0.
- **Not confirmed:** a positive coefficient without the OOS gain.
- **Contradicted:** a negative coefficient.

Any test added after seeing results is labelled exploratory.

## Results (2026-12-20, labelled after the plan was committed)

**Labelling.**
- 40,323 answer sentences in 2,017 packs, 0 failures, about 1h50m on the subscription
  ($2.94 API-equivalent).
- One sentence came back with a null stance ("This has gone down."). It is counted as
  `irrelevant`, so it cannot move the score.
- The lake build runs 146 contract checks: 145 pass, plus the known EA-MPD warning.

**Sample.** 255 meetings, 1999-12-02 … 2025-10-30. The SD of `qa_net` is 0.146.

| Test | coef | p | n |
|---|---|---|---|
| **H3** qa_net, full sample | +8.63 | 0.034 | 255 |
| **H3b** qa_net, from Nov 2011 | −1.80 | 0.700 | 125 |
| Robustness: outcome DE 2y | +12.28 | 0.008 | 255 |
| Robustness: policy-topic qa_net | +2.16 | 0.185 | 254 |
| Robustness: without qa_net_prev | +2.07 | 0.447 | 255 |
| Robustness: H3b without qa_net_prev | −0.72 | 0.809 | 125 |

**Out-of-sample, 2008 on** (n 171):
- OOS R² vs the phase 7 model: **−0.038**. Adding the Q&A terms makes the forecasts worse.
- Sign hit rate on moves ≥ 1 bp: 51.6% vs 65.6% for phase 7 (n 93).

**Decision (pre-registered rule): not confirmed.** H3 is positive with p < 0.05, but the
out-of-sample gain is negative.

**Reading.**
- The question that motivated this note was whether the post-2011 news moved into the
  answers. With this measure, the answer is no: H3b is flat.
- The full-sample effect appears only when `qa_net_prev` is in the model. So what
  carries information is the *change* in answer tone from one meeting to the next, not
  its level, and mostly before 2011. That is the same period where the statement score
  already worked.
- With a 1×4 test family, p 0.034 would not survive a Bonferroni correction either.
- A sentence-level tone count over a whole Q&A is probably too blunt. Most answers
  explain rather than signal, and the market reacts to one or two lines.

**Deviation from the plan.** The plan said to freeze 2026 intraday predictions from the
H3 model. They were not frozen: the model failed its own out-of-sample criterion on
training data, so a holdout of 9 meetings could not overturn the decision. This is
recorded here rather than done silently.

**Kept.** `silver.qa_sentences`, `silver.qa_label` and `gold.meeting_qa_stance` stay in
the lake. The assistant can query them, and they are the input for a sharper Q&A
measure. One candidate is to score only the answers to questions about the rate path.
Any such measure would be a new, separately pre-registered test.
