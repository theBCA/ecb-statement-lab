-- meeting_text_change: how much the statement changed versus the previous one.
-- One row per policy meeting that has a predecessor. These are the text
-- features for phase 7, before any LLM: "did they change the wording, and how much?"
WITH ops AS (
  SELECT * FROM {{ ref('silver', 'sentence_alignment') }}
),
counts AS (
  SELECT
    meeting_date,
    any_value(prev_meeting_date)                       AS prev_meeting_date,
    count_if(op <> 'deleted')                          AS n_sentences,
    count_if(op = 'unchanged')                         AS n_unchanged,
    count_if(op = 'modified')                          AS n_modified,
    count_if(op = 'moved')                             AS n_moved,
    count_if(op = 'added')                             AS n_added,
    count_if(op = 'deleted')                           AS n_deleted,
    -- 0 = every sentence carried over verbatim, 1 = all new. Deleted sentences
    -- do not count: dropping a phrase is captured on the modified sentence.
    1 - avg(CASE WHEN op <> 'deleted' THEN similarity END) AS change_intensity
  FROM ops
  GROUP BY meeting_date
),
-- Baseline from the literature (Ehrmann & Talmi 2020): similarity of the two
-- statements as bags of words, no alignment. Pure SQL with array functions.
words AS (
  SELECT meeting_date,
         array_distinct(filter(split(lower(statement_text), '[^a-z0-9%]+'), w -> length(w) > 0)) AS w
  FROM {{ ref('silver', 'statements') }}
),
jaccard AS (
  SELECT c.meeting_date,
         size(array_intersect(a.w, b.w)) / size(array_union(a.w, b.w)) AS doc_jaccard
  FROM counts c
  JOIN words a ON a.meeting_date = c.meeting_date
  JOIN words b ON b.meeting_date = c.prev_meeting_date
),
prev_len AS (
  SELECT meeting_date, n_chars FROM {{ ref('silver', 'statements') }}
)
SELECT
  CAST(date_format(c.meeting_date, 'yyyyMMdd') AS INT)      AS meeting_key,
  CAST(date_format(c.prev_meeting_date, 'yyyyMMdd') AS INT) AS prev_meeting_key,
  c.meeting_date,
  c.prev_meeting_date,
  datediff(c.meeting_date, c.prev_meeting_date)             AS days_since_prev_statement,
  c.n_sentences, c.n_unchanged, c.n_modified, c.n_moved, c.n_added, c.n_deleted,
  round(c.change_intensity, 4)                              AS change_intensity,
  round(j.doc_jaccard, 4)                                   AS doc_jaccard,
  -- Staff projections are presented in Mar/Jun/Sep/Dec: those statements carry
  -- a projections block, so they change more by construction. A control for phase 7.
  month(c.meeting_date) IN (3, 6, 9, 12)                    AS is_projection_month,
  -- A diff against an informal short statement (2007-08-02) is not comparable.
  p.n_chars < 2000                                          AS prev_statement_is_short
FROM counts c
JOIN jaccard j USING (meeting_date)
JOIN prev_len p ON p.meeting_date = c.prev_meeting_date
