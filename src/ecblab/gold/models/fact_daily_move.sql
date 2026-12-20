-- fact_daily_move: one row per (meeting, daily series): close-to-close change
-- from the last observation BEFORE the meeting day to the meeting day itself.
--
-- "Last observation before" is an as-of join: weekends, holidays and missing
-- days mean t-1 is not simply yesterday. max_by(value, obs_date) picks the
-- value at the latest date in the look-back window. The window is capped at
-- 7 days so a long data gap never produces a stale "previous" value.
--
-- Caveat (see docs/notes/00-prior-work.md): daily data cannot separate the
-- statement from the rest of the day. It is the robustness check, not the main test.
WITH obs AS (
  SELECT series, obs_date, value
  FROM {{ ref('silver', 'market_daily') }}
  WHERE NOT is_missing
),
m AS (
  SELECT meeting_key, meeting_date FROM {{ ref('gold', 'dim_meeting') }}
),
on_day AS (
  SELECT m.meeting_key, m.meeting_date, o.series, o.value AS value_t
  FROM m JOIN obs o ON o.obs_date = m.meeting_date
),
before AS (
  SELECT m.meeting_key, o.series,
         max(o.obs_date)             AS prev_date,
         max_by(o.value, o.obs_date) AS value_prev
  FROM m
  JOIN obs o
    ON o.obs_date <  m.meeting_date
   AND o.obs_date >= date_sub(m.meeting_date, 7)
  GROUP BY m.meeting_key, o.series
)
SELECT
  d.meeting_key,
  d.series                         AS instrument_key,
  b.prev_date,
  d.meeting_date                   AS obs_date,
  b.value_prev,
  d.value_t,
  CASE WHEN d.series = 'eurusd'
       THEN (d.value_t / b.value_prev - 1) * 100   -- percent
       ELSE (d.value_t - b.value_prev) * 100       -- yields in % -> basis points
  END                              AS change,
  CASE WHEN d.series = 'eurusd' THEN 'pct' ELSE 'bp' END AS unit
FROM on_day d
JOIN before b ON b.meeting_key = d.meeting_key AND b.series = d.series
