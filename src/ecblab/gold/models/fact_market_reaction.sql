-- fact_market_reaction: one row per (meeting, window, instrument), intraday.
-- Grain stated explicitly because it is the first thing to get wrong in a fact table.
--
-- The window join is an SCD2 range join: the window version whose validity
-- covers the event date. Exactly one version matches per row (checked).
-- NULL changes (instrument not quoted yet, e.g. early OIS tenors) are not
-- observations, so they are not facts: they are dropped here and counted by a check.
SELECT
  CAST(date_format(e.event_date, 'yyyyMMdd') AS INT) AS meeting_key,
  w.window_key,
  e.instrument                                       AS instrument_key,
  e.change,
  e.unit,
  e.source_sha256                                    AS eampd_release
FROM {{ ref('silver', 'eampd_windows') }} e
JOIN {{ ref('gold', 'dim_window') }} w
  ON w.window_code = e.window
 AND e.event_date BETWEEN w.valid_from AND w.valid_to
WHERE e.change IS NOT NULL
