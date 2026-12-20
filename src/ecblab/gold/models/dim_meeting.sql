-- dim_meeting: one row per ECB monetary policy event or statement page.
--
-- Two sources, neither complete on its own:
--   EA-MPD events   : every policy announcement 1999-2025, but no text
--   statement pages : the text, but also non-policy events and dates after EA-MPD coverage
-- A FULL OUTER JOIN keeps rows from both sides; COALESCE picks the date from
-- whichever side has it.
WITH events AS (
  SELECT DISTINCT event_date FROM {{ ref('silver', 'eampd_windows') }}
),
coverage AS (
  SELECT max(event_date) AS coverage_end FROM events
),
pages AS (
  SELECT meeting_date, is_policy_meeting, boundary_rule, n_paragraphs, n_chars, speakers
  FROM {{ ref('silver', 'statements') }}
),
unioned AS (
  SELECT
    coalesce(e.event_date, p.meeting_date) AS meeting_date,
    e.event_date IS NOT NULL               AS in_eampd,
    p.meeting_date IS NOT NULL             AS has_statement,
    p.is_policy_meeting                    AS page_policy_flag,
    p.boundary_rule, p.n_paragraphs, p.n_chars, p.speakers
  FROM events e
  FULL OUTER JOIN pages p ON e.event_date = p.meeting_date
)
SELECT
  CAST(date_format(u.meeting_date, 'yyyyMMdd') AS INT) AS meeting_key,
  u.meeting_date,
  pr.president_key,
  pr.president,
  -- TRUE: in the EA-MPD calendar. FALSE: inside its coverage but absent
  -- (stress test results, hearings). NULL: after coverage, not known yet.
  CASE
    WHEN u.in_eampd THEN TRUE
    WHEN u.meeting_date <= c.coverage_end THEN FALSE
  END AS is_policy_meeting,
  u.in_eampd,
  u.has_statement,
  u.boundary_rule,
  u.n_paragraphs,
  u.n_chars AS statement_chars,
  u.speakers,
  -- Usually the president reads the statement; occasionally the vice-president
  -- chairs instead (e.g. 2003-09-04, Papademos). NULL when there is no page.
  CASE WHEN u.has_statement THEN lower(u.speakers) LIKE concat('%', lower(pr.last_name), '%') END
    AS chaired_by_president,
  -- EA-MPD measures with different minute windows before/after July 2022.
  CASE WHEN u.meeting_date < DATE'2022-07-01' THEN 'v1' ELSE 'v2' END AS window_version,
  -- LAG looks at the previous row in date order: the gap between meetings
  -- (~4-6 weeks normally) separates scheduled meetings from emergency ones.
  datediff(u.meeting_date, lag(u.meeting_date) OVER (ORDER BY u.meeting_date)) AS days_since_prev_event
FROM unioned u
CROSS JOIN coverage c
LEFT JOIN {{ ref('gold', 'dim_president') }} pr
  ON u.meeting_date BETWEEN pr.valid_from AND pr.valid_to
