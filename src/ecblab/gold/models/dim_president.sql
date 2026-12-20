-- dim_president: ECB presidents with their terms (SCD type 2 by validity range).
-- Facts find "who was president" with a range join:
--   meeting_date BETWEEN valid_from AND valid_to
-- valid_to = 9999-12-31 marks the current row (avoids NULL handling in joins).
SELECT * FROM VALUES
  (1, 'Wim Duisenberg',      'Duisenberg', DATE'1998-06-01', DATE'2003-10-31'),
  (2, 'Jean-Claude Trichet', 'Trichet',    DATE'2003-11-01', DATE'2011-10-31'),
  (3, 'Mario Draghi',        'Draghi',     DATE'2011-11-01', DATE'2019-10-31'),
  (4, 'Christine Lagarde',   'Lagarde',    DATE'2019-11-01', DATE'9999-12-31')
AS t(president_key, president, last_name, valid_from, valid_to)
