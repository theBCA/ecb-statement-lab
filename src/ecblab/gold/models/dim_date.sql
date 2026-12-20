-- dim_date: one row per calendar day, 1999-01-01 .. 2030-12-31.
-- Generated, not loaded: sequence() builds an array of dates, explode() turns
-- it into rows. Every date-keyed fact can join here for calendar attributes.
SELECT
  CAST(date_format(d, 'yyyyMMdd') AS INT) AS date_key,
  d                                        AS date,
  year(d)                                  AS year,
  quarter(d)                               AS quarter,
  month(d)                                 AS month,
  dayofweek(d)                             AS day_of_week,   -- 1 = Sunday ... 7 = Saturday
  date_format(d, 'EEEE')                   AS day_name,
  dayofweek(d) IN (1, 7)                   AS is_weekend
FROM (SELECT explode(sequence(DATE'1999-01-01', DATE'2030-12-31', INTERVAL 1 DAY)) AS d)
