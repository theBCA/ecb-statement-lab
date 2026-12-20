-- dim_window: the EA-MPD event windows, versioned (SCD type 2).
-- EA-MPD changed the minute windows in July 2022 (press release moved later).
-- A fact row joins the version valid on its event date, so every number keeps
-- the definition it was actually measured with. Times are CET (Frankfurt).
SELECT
  concat(window_code, '_v', version) AS window_key,
  *
FROM VALUES
  ('press_release',    1, 'Decision press release',   '13:25-13:35', '14:00-14:10', DATE'1999-01-01', DATE'2022-06-30'),
  ('press_release',    2, 'Decision press release',   '13:55-14:05', '14:30-14:40', DATE'2022-07-01', DATE'9999-12-31'),
  ('press_conference', 1, 'Statement and Q&A',        '14:15-14:25', '15:40-15:50', DATE'1999-01-01', DATE'2022-06-30'),
  ('press_conference', 2, 'Statement and Q&A',        '14:30-14:40', '15:55-16:05', DATE'2022-07-01', DATE'9999-12-31'),
  ('monetary_event',   1, 'Release through Q&A end',  '13:25-13:35', '15:40-15:50', DATE'1999-01-01', DATE'2022-06-30'),
  ('monetary_event',   2, 'Release through Q&A end',  '13:55-14:05', '15:55-16:05', DATE'2022-07-01', DATE'9999-12-31')
AS t(window_code, version, label, pre_window_cet, post_window_cet, valid_from, valid_to)
