-- meeting_stance: LLM-labelled direction of each statement's changes, per meeting.
-- Input is silver.change_label (one label per changed sentence, see ecblab.llm).
-- Two scores per meeting:
--   stance_shift (headline): how much more hawkish the new wording is than the old,
--     from SENTENCE stances: sum(after) - sum(before) over changed sentences,
--     hawkish = +1, dovish = -1, per labelled change. Unchanged sentences cancel out.
--     Sentence stance is the label validated against human annotators (kappa 0.52).
--   net_hawkishness: from the CHANGE label ("what does this change signal?"). Not
--     validated, and it misreads rewrites: on 2022-07-21 "we intend to raise rates
--     by 25 bp" was deleted (read as dovish) and replaced by a 50 bp hike. Kept for
--     comparison only.
WITH labels AS (
  SELECT * FROM {{ ref('silver', 'change_label') }}
),
agg AS (
  SELECT
    meeting_date,
    count(*)                                  AS n_labelled,
    count_if(change_stance = 'hawkish')       AS n_hawkish,
    count_if(change_stance = 'dovish')        AS n_dovish,
    count_if(change_stance = 'neutral')       AS n_neutral,
    sum(CASE after_stance WHEN 'hawkish' THEN 1 WHEN 'dovish' THEN -1 ELSE 0 END)
      - sum(CASE before_stance WHEN 'hawkish' THEN 1 WHEN 'dovish' THEN -1 ELSE 0 END) AS shift,
    -- Topic-level nets: the market may react to a rates or guidance change but not
    -- to a rewritten paragraph on structural reforms.
    sum(CASE change_stance WHEN 'hawkish' THEN 1 WHEN 'dovish' THEN -1 ELSE 0 END)
      FILTER (WHERE topic IN ('policy_rates', 'forward_guidance', 'balance_sheet')) AS net_policy,
    sum(CASE change_stance WHEN 'hawkish' THEN 1 WHEN 'dovish' THEN -1 ELSE 0 END)
      FILTER (WHERE topic IN ('inflation', 'growth', 'risks', 'financial_conditions')) AS net_outlook,
    any_value(model)                          AS model
  FROM labels
  GROUP BY meeting_date
)
SELECT
  CAST(date_format(meeting_date, 'yyyyMMdd') AS INT)          AS meeting_key,
  meeting_date,
  n_labelled, n_hawkish, n_dovish, n_neutral,
  round(shift / n_labelled, 4)                                AS stance_shift,
  round((n_hawkish - n_dovish) / n_labelled, 4)               AS net_hawkishness,
  coalesce(net_policy, 0)                                     AS net_policy,
  coalesce(net_outlook, 0)                                    AS net_outlook,
  model
FROM agg
