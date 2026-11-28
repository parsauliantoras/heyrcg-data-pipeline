-- Calendar dimension, 2023-10-01..2024-12-31 (wider than Q1-Q2 2024: booking created_at starts Oct 2023,
-- some delta stays are after June). date_key -1 is the unknown / out-of-range member.
CREATE OR REPLACE TABLE mart.dim_date AS
WITH calendar_days AS (
  SELECT
    CAST(CAL.generate_series AS DATE) AS calendar_date
  FROM
    generate_series(DATE '2023-10-01', DATE '2024-12-31', INTERVAL 1 DAY) AS CAL
)

SELECT
  -- Date Key
  CAST(strftime(CDY.calendar_date, '%Y%m%d') AS INTEGER) AS date_key,

  -- Calendar Attributes
  CDY.calendar_date,
  year(CDY.calendar_date) AS year_no,
  quarter(CDY.calendar_date) AS quarter_no,
  month(CDY.calendar_date) AS month_no,
  monthname(CDY.calendar_date) AS month_name,
  CAST(date_trunc('month', CDY.calendar_date) AS DATE) AS month_start_date,
  day(CDY.calendar_date) AS day_of_month,
  isodow(CDY.calendar_date) AS day_of_week_no,
  dayname(CDY.calendar_date) AS day_name,
  isodow(CDY.calendar_date) IN (6, 7) AS is_weekend,

  -- Audit Columns
  current_localtimestamp() AS created_at,
  current_localtimestamp() AS updated_at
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
  current_localtimestamp(),
  current_localtimestamp();

ALTER TABLE mart.dim_date ADD PRIMARY KEY (date_key);
