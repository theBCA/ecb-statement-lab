-- dim_instrument: every measured instrument, from both sources, with attributes
-- parsed from its code (OIS_2Y -> ois / EA / 2 years; DE10Y -> govt_bond / DE / 10).
WITH eampd AS (
  SELECT DISTINCT instrument AS code, unit, 'ea_mpd' AS source
  FROM {{ ref('silver', 'eampd_windows') }}
),
-- Derived from the data, not a hand-kept list: a series added to ingestion
-- appears here automatically (a hard-coded list once left a fact key orphaned).
daily AS (
  SELECT DISTINCT
    series AS code,
    CASE WHEN series = 'eurusd' THEN 'pct' ELSE 'bp' END AS unit,
    'ecb_data_portal' AS source
  FROM {{ ref('silver', 'market_daily') }}
),
codes AS (SELECT * FROM eampd UNION ALL SELECT * FROM daily),
parsed AS (
  SELECT
    code, unit, source,
    regexp_extract(code, '([0-9]+)([WMY])$', 1) AS tenor_n,
    regexp_extract(code, '([0-9]+)([WMY])$', 2) AS tenor_unit
  FROM codes
)
SELECT
  code AS instrument_key,
  code,
  CASE
    WHEN code LIKE 'OIS%'                     THEN 'ois'
    WHEN code RLIKE '^(DE|IT|FR|ES)[0-9]'     THEN 'govt_bond'
    WHEN code LIKE 'ea_aaa%'                  THEN 'govt_curve'
    WHEN code IN ('STOXX50', 'SX7E')          THEN 'equity'
    WHEN code RLIKE '^EUR' OR code = 'eurusd' THEN 'fx'
  END AS asset_class,
  CASE
    WHEN code RLIKE '^(DE|IT|FR|ES)[0-9]' THEN substr(code, 1, 2)
    ELSE 'EA'
  END AS country,
  CASE
    WHEN code = 'OIS_SW'     THEN 7 / 365.25          -- "spot week": 1-week OIS
    WHEN code LIKE 'ea_aaa%' THEN CAST(regexp_extract(code, '([0-9]+)y$', 1) AS DOUBLE)
    WHEN tenor_unit = 'W'    THEN CAST(tenor_n AS DOUBLE) * 7 / 365.25
    WHEN tenor_unit = 'M'    THEN CAST(tenor_n AS DOUBLE) / 12
    WHEN tenor_unit = 'Y'    THEN CAST(tenor_n AS DOUBLE)
  END AS tenor_years,
  unit,
  source,
  CASE code WHEN 'SX7E' THEN 'Euro STOXX Banks' WHEN 'STOXX50' THEN 'Euro STOXX 50' END AS description
FROM parsed
