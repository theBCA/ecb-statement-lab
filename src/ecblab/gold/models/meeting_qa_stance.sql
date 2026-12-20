-- meeting_qa_stance: tone of the ECB's answers in each press-conference Q&A.
-- Input is silver.qa_label: one stance per ECB answer sentence (journalists' questions
-- are not labelled). Scores, hawkish = +1, dovish = -1:
--   qa_net         (hawkish - dovish) / labelled answer sentences      (headline, pre-registered)
--   qa_net_prev    qa_net of the previous meeting with a transcript    (control: style persistence)
--   qa_net_policy  same as qa_net over policy-topic sentences only     (robustness)
WITH agg AS (
  SELECT
    meeting_date,
    count(*)                                   AS n_answers,
    count_if(stance = 'hawkish')               AS n_hawkish,
    count_if(stance = 'dovish')                AS n_dovish,
    count_if(topic IN ('policy_rates', 'forward_guidance', 'balance_sheet')) AS n_policy,
    sum(CASE stance WHEN 'hawkish' THEN 1 WHEN 'dovish' THEN -1 ELSE 0 END)
      FILTER (WHERE topic IN ('policy_rates', 'forward_guidance', 'balance_sheet')) AS net_policy_sum,
    any_value(model)                           AS model
  FROM {{ ref('silver', 'qa_label') }}
  GROUP BY meeting_date
),
scored AS (
  SELECT *,
         round((n_hawkish - n_dovish) / n_answers, 4)                       AS qa_net,
         CASE WHEN n_policy > 0 THEN round(net_policy_sum / n_policy, 4) END AS qa_net_policy
  FROM agg
)
SELECT
  CAST(date_format(meeting_date, 'yyyyMMdd') AS INT)                  AS meeting_key,
  meeting_date, n_answers, n_hawkish, n_dovish, n_policy,
  qa_net,
  lag(qa_net) OVER (ORDER BY meeting_date)                            AS qa_net_prev,
  qa_net_policy,
  model
FROM scored
