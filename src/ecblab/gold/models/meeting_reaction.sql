-- meeting_reaction: the analysis table. One row per policy meeting that has a
-- statement, with the headline reactions as columns.
--
-- Long -> wide with conditional aggregation: max(CASE WHEN ... THEN change END)
-- picks one cell per column; GROUP BY collapses to one row per meeting. Each
-- (meeting, window, instrument) is unique in the fact, so max() never mixes values.
WITH f AS (
  SELECT f.meeting_key, w.window_code, f.instrument_key, f.change
  FROM {{ ref('gold', 'fact_market_reaction') }} f
  JOIN {{ ref('gold', 'dim_window') }} w USING (window_key)
),
pivot AS (
  SELECT
    meeting_key,
    max(CASE WHEN window_code = 'press_release'    AND instrument_key = 'OIS_2Y' THEN change END) AS ois2y_release_bp,
    max(CASE WHEN window_code = 'press_conference' AND instrument_key = 'OIS_2Y' THEN change END) AS ois2y_conference_bp,
    max(CASE WHEN window_code = 'press_conference' AND instrument_key = 'DE2Y'   THEN change END) AS de2y_conference_bp,
    max(CASE WHEN window_code = 'press_conference' AND instrument_key = 'DE10Y'  THEN change END) AS de10y_conference_bp,
    max(CASE WHEN window_code = 'press_conference' AND instrument_key = 'DE5Y'   THEN change END) AS de5y_conference_bp,
    max(CASE WHEN window_code = 'press_release'    AND instrument_key = 'DE5Y'   THEN change END) AS de5y_release_bp,
    max(CASE WHEN window_code = 'press_release'    AND instrument_key = 'DE10Y'  THEN change END) AS de10y_release_bp,
    max(CASE WHEN window_code = 'press_conference' AND instrument_key = 'OIS_5Y' THEN change END) AS ois5y_conference_bp,
    max(CASE WHEN window_code = 'press_release'    AND instrument_key = 'OIS_5Y' THEN change END) AS ois5y_release_bp,
    max(CASE WHEN window_code = 'press_conference' AND instrument_key = 'OIS_10Y' THEN change END) AS ois10y_conference_bp,
    max(CASE WHEN window_code = 'press_release'    AND instrument_key = 'OIS_10Y' THEN change END) AS ois10y_release_bp,
    max(CASE WHEN window_code = 'press_conference' AND instrument_key = 'IT10Y'  THEN change END) AS it10y_conference_bp,
    max(CASE WHEN window_code = 'press_conference' AND instrument_key = 'EURUSD' THEN change END) AS eurusd_conference_pct,
    max(CASE WHEN window_code = 'press_conference' AND instrument_key = 'STOXX50' THEN change END) AS stoxx50_conference_pct,
    max(CASE WHEN window_code = 'monetary_event'   AND instrument_key = 'OIS_2Y' THEN change END) AS ois2y_event_bp
  FROM f
  GROUP BY meeting_key
),
daily AS (
  SELECT meeting_key,
         max(CASE WHEN instrument_key = 'ea_aaa_2y' THEN change END) AS aaa2y_daily_bp,
         max(CASE WHEN instrument_key = 'eurusd'    THEN change END) AS eurusd_daily_pct
  FROM {{ ref('gold', 'fact_daily_move') }}
  GROUP BY meeting_key
)
SELECT
  m.meeting_key, m.meeting_date, m.president, m.window_version, m.days_since_prev_event,
  p.ois2y_release_bp, p.ois2y_conference_bp, p.ois2y_event_bp,
  p.de2y_conference_bp, p.de10y_conference_bp, p.it10y_conference_bp,
  p.de5y_conference_bp, p.de5y_release_bp, p.de10y_release_bp,
  p.ois5y_conference_bp, p.ois5y_release_bp, p.ois10y_conference_bp, p.ois10y_release_bp,
  p.eurusd_conference_pct, p.stoxx50_conference_pct,
  d.aaa2y_daily_bp, d.eurusd_daily_pct,
  t.n_modified, t.n_added, t.n_deleted, t.change_intensity, t.doc_jaccard,
  t.is_projection_month, t.prev_statement_is_short,
  s.stance_shift, s.net_hawkishness, s.net_policy, s.net_outlook,
  q.qa_net, q.qa_net_prev, q.qa_net_policy, q.n_answers AS qa_n_answers
FROM {{ ref('gold', 'dim_meeting') }} m
LEFT JOIN pivot p USING (meeting_key)
LEFT JOIN daily d USING (meeting_key)
LEFT JOIN {{ ref('gold', 'meeting_text_change') }} t USING (meeting_key)
LEFT JOIN {{ ref('gold', 'meeting_stance') }} s USING (meeting_key)
LEFT JOIN {{ ref('gold', 'meeting_qa_stance') }} q USING (meeting_key)
WHERE m.has_statement AND m.is_policy_meeting IS DISTINCT FROM FALSE
