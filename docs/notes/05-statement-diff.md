# Phase 5: Statement diff (sentence alignment)

## Goal
For each policy statement, compared with the previous one: which sentences were
carried over unchanged, reworded (and which words changed), added, dropped or moved.
This is the unit the LLM labels in phase 6 ("is this change hawkish or dovish?")
and the source of the first text features for phase 7.

## Why not `diff`, and why not embeddings
- Plain `diff` matches only identical lines. In Jan 2024 only 20 of 58
  sentences were verbatim copies of Dec 2023; most of the rest were the same
  sentence with a few words changed. These need a *similarity-based* match.
- Embeddings are built to ignore wording. "rates at their present **or lower**
  levels" and "rates at their present levels" are nearly the same vector, yet
  dropping "or lower" was a policy signal (2014→2016 guidance changes). We want
  the wording, so we use **lexical** similarity. It is also deterministic, free, and explainable.

## Algorithm (`src/ecblab/text/diff.py`, about 120 lines, no dependencies)
1. **Tokens:** lower case, numbers kept whole (`2.9%`), every date mapped to one token.
   Otherwise "14 December 2023" → "25 January 2024" counted as a change.
2. **Similarity:** `difflib` ratio on token lists, an order-aware edit similarity. A cheap
   set-overlap prefilter skips pairs that cannot reach the threshold.
3. **Monotonic alignment by dynamic programming:** choose the order-preserving pairs with
   the highest total similarity (Needleman–Wunsch without gap penalties).
   - O(n·m), about 5–7 ms per statement pair.
   - Order is information: the statement has a fixed structure, so a generic "risks are
     balanced" sentence matches its own section, not a look-alike elsewhere (tested).
4. **Moved:** a sentence that changed position cannot be in a monotonic
   alignment. A second pass pairs unmatched old/new sentences with similarity ≥ 0.8.
5. **Word diff** for modified sentences: `removed_words` / `inserted_words`.

Example, 2012-07-05 → 2012-08-02 (July cut, August hold):
`-[cut | by]  +[keep | unchanged following the decrease of | in july]`

## Tables
| Table | Grain | Rows |
|---|---|---|
| silver.sentence_alignment | (meeting, alignment step) | 25,956 |
| gold.meeting_text_change | policy meeting with a predecessor | 281 |
| gold.meeting_reaction | + `n_modified, n_added, n_deleted, change_intensity, doc_jaccard, is_projection_month, prev_statement_is_short` | 282 |

- **Pairs:** consecutive *policy* statements. Stress-test pages and similar are skipped.
  Boilerplate ("Good afternoon") is dropped before aligning.
- **`change_intensity`** = 1 − mean similarity over new sentences (0 = verbatim copy, 1 = all new).
- **`doc_jaccard`** = bag-of-words overlap of the two statements, computed in pure SQL with array
  functions. This is the literature's baseline (Ehrmann & Talmi), so phase 7 can test whether
  the alignment adds anything beyond it.

## Contracts (2 new, 104 checks in total)
Conservation, in both directions: **every non-boilerplate sentence of both
statements appears exactly once** in the alignment. The op and the similarity
must agree (unchanged = 1.0, modified ∈ [0.5, 1), added/deleted = 0), and the
sentence counts in the Gold summary must add up.

## What the data shows
- **The template is a Trichet/Draghi invention.**

  | President | Mean change intensity |
  |---|---|
  | Duisenberg | 0.89 |
  | Trichet | 0.59 / 0.68 (non-projection / projection months) |
  | Draghi | 0.40 / 0.50 |
  | Lagarde | 0.56 / 0.63 |

  The 2000 statements were rewritten from scratch each time: the closest sentence pairs
  are around 0.4 similar. I checked by hand; it is not an artifact. **Consequence for
  phase 7:** "how much changed" is regime-dependent, so the president/era must be
  controlled for, or the measure standardised within era.
- **Least-changed meetings** (Draghi, 2017–2018): more than half the sentences verbatim, 15–23 modified.
- **2007-08-02 has `change_intensity` = 1** because the statement was the informal short intro
  (see phase 4). It is flagged `prev_statement_is_short` / excluded.
- **Teaser, not a result:** Spearman between `change_intensity` and |ΔOIS 2y| in
  the conference window is 0.20 (n = 262); for `doc_jaccard` it is −0.21. Both are
  confounded by era until phase 7 controls for it.

## Threshold sensitivity (MATCH_MIN = 0.5)
On 20 consecutive pairs, each ±0.1 moves about 5 pp between "modified" and "added". "Unchanged"
is threshold-free. The value is a parameter, not a truth: phase 6 hand-labels
a sample of alignments, and the threshold is chosen on that sample (precision
of "modified" matches).

## Interview talking points
- Sequence alignment and dynamic programming applied to documents. Why monotonic, and how moved sentences are handled.
- Lexical vs semantic similarity: pick the one whose invariances match the question.
- Conservation checks on a transformation: nothing lost, nothing duplicated.
- A threshold is a modelling choice and needs a labelled sample, not a guess.
