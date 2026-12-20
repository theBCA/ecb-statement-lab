# Phase 6: LLM labelling of statement changes

## Goal
Give every changed sentence (phase 5) a direction: hawkish, dovish or neutral,
plus a topic. Then roll the labels up to one score per meeting for the event
study in phase 7. Two rules: measure the labeller against human labels before
trusting it, and keep the cost close to zero.

## What is labelled
For each change the model returns, in one structured answer:
- `before_stance` / `after_stance`: the stance of the old and the new sentence on
  their own (hawkish / dovish / neutral / irrelevant).
- `change_stance`: what the change signals relative to the previous statement.
- `topic`: one of eight (policy rates, forward guidance, inflation, growth, risks,
  balance sheet, financial conditions, other).

## Measuring before trusting
The author is not a monetary-policy expert, so no hand-labelled gold set: the
reference is **gtfintechlab/european_central_bank** (Shah, Sukhani, Pardawala et
al. 2025, *Words That Unite The World*): 1,000 sentences from ECB meeting accounts
2015–2024, stance labelled by human annotators, fixed 700/150/150 split. Licence
CC BY-NC-SA 4.0: `ecblab llm eval` downloads it; it is never committed.

Prompt and settings were compared on `val`; each final configuration was scored
**once** on `test`. Three classes (hawkish / dovish / other):

| Model, effort | val accuracy | test accuracy | test macro-F1 | test κ |
|---|---|---|---|---|
| Claude Haiku 5.5, low | 0.700 | 0.687 | 0.680 | 0.52 |
| Claude Haiku 5.5, medium | 0.673 | – | – | – |
| Claude Sonnet 5.5, low | 0.673 | 0.707 | 0.702 | 0.55 |

All three settings land near 0.70. A model 20× the price and more thinking do not
help: the ceiling looks like annotation noise and genre, not model capacity.
Choice: **Haiku 5.5, low effort**. Results of every run are appended to
`docs/results/llm_eval.jsonl`.

Caveat: accounts (minutes) are not statements. Similar language, different genre.

## Cost
- **No API credits.** `SubscriptionClient` runs the Claude Code CLI headless on a
  Claude subscription (`claude -p`, tools, settings, MCP and session history off,
  JSON schema on), behind the same interface as the Anthropic SDK client. The
  Console API path (`--backend api`) stays available.
- Packing: 20 changes per request, so the instructions are sent once per 20.
- Structured output (JSON schema): every answer parses, only allowed labels.
  Truncated or incomplete answers are rejected and retried.
- Local response cache keyed by (prompt version, model, effort, request): a re-run
  never pays twice, and a stopped run resumes where it stopped.
- Usage guard: between rounds the run reads the subscription's usage; past 80% of
  the 5-hour window it sleeps until the reset, past 85% of the week it stops.

Full run: 23,204 changes, 1,161 requests, 0 failures, about 75 minutes with 3
parallel workers, 17 points of the 5-hour window. At API prices it would have
cost $1.88 (standard) or $0.94 (Batch API).

## Pipeline
1. `ecblab llm export`: `silver.sentence_alignment` → `data/llm/changes.jsonl`.
2. `ecblab llm label`: resumable labelling run (no Spark needed).
3. `ecblab llm load`: results → `landing/ecb_llm/change_label.jsonl` →
   `silver.change_label`. The labels are a landed source like any other, so the
   Databricks build (`ecblab dbx upload` + run) rebuilds the same table.

`gold.meeting_stance` rolls the labels up per meeting. Contracts: every change
labelled exactly once (a partial run cannot pass silently), labels point at a real
change of the same op, accepted values, one row per text-change meeting.

## Two scores, and a first warning
- `stance_shift` (headline): Σ after-sentence stance − Σ before-sentence stance
  over the changed sentences, per change (hawkish +1, dovish −1). It uses the
  sentence stance, which is the label we validated.
- `net_hawkishness`: (hawkish − dovish) change labels per change. Not validated,
  and it misreads rewrites: on 2022-07-21 "we intend to raise rates by 25 bp" was
  deleted (read as dovish) and replaced by the decision to hike by 50 bp.

A spot check of known meetings is sobering: cut and easing meetings look right
(2014-06-05 −0.18, 2019-09-12 −0.23), but hiking meetings (2008-07-03,
2011-04-07, 2022-07-21) come out slightly *dovish* on both scores. A likely
reason: hikes often came with a weaker growth outlook, and most changed sentences
describe the outlook, not the decision. No score was tuned after this look, to
keep phase 7 honest; the event study decides which score, if any, carries
information about the market reaction.

## Labels by op
| op | hawkish | dovish | neutral |
|---|---|---|---|
| added | 2,562 | 2,400 | 4,147 |
| deleted | 2,606 | 2,675 | 3,799 |
| modified | 872 | 896 | 3,173 |
| moved | 6 | 4 | 64 |
