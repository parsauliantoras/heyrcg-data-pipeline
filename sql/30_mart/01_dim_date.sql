-- Calendar dimension, 2020-01-01..2030-12-31: covers Q1-Q2 2024 (brief), booking created_at from Oct 2023 and
-- future stays in later deltas, so a valid date never falls back to the unknown member -1.
CREATE OR REPLACE TABLE mart.dim_date AS
WITH calendar_days AS (
  SELECT
    CAST(CAL.generate_series AS DATE) AS calendar_date
  FROM
    GENERATE_SERIES(DATE '2020-01-01', DATE '2030-12-31', INTERVAL 1 DAY) AS CAL
)

SELECT
  -- Date Key
  CAST(STRFTIME(CDY.calendar_date, '%Y%m%d') AS INTEGER) AS date_key,

  -- Calendar Attributes
  CDY.calendar_date,
  YEAR(CDY.calendar_date) AS year_no,
  QUARTER(CDY.calendar_date) AS quarter_no,
  MONTH(CDY.calendar_date) AS month_no,
  MONTHNAME(CDY.calendar_date) AS month_name,
  CAST(DATE_TRUNC('month', CDY.calendar_date) AS DATE) AS month_start_date,
  DAY(CDY.calendar_date) AS day_of_month,
  ISODOW(CDY.calendar_date) AS day_of_week_no,
  DAYNAME(CDY.calendar_date) AS day_name,
  ISODOW(CDY.calendar_date) IN (6, 7) AS is_weekend,

  -- Audit Columns
  CURRENT_LOCALTIMESTAMP() AS created_at,
  CURRENT_LOCALTIMESTAMP() AS updated_at
FROM
  calendar_days AS CDY
UNION ALL
SELECT
  -1,
  NULL,
  NULL,
  NULL,
  NULL,
  'Unknown',
  NULL,
  NULL,
  NULL,
  'Unknown',
  NULL,
  CURRENT_LOCALTIMESTAMP(),
  CURRENT_LOCALTIMESTAMP();

ALTER TABLE mart.dim_date ADD PRIMARY KEY (date_key);
