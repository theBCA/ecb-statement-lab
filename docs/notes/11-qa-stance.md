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
