-- Report views answering the brief's two questions. Settings come from meta.report_config.

CREATE OR REPLACE VIEW mart.rpt_monthly_revenue_by_hotel AS
WITH room_revenue_by_check_in AS (
  SELECT
    DCI.month_start_date,
    FBK.hotel_sk,
    CAST(SUM(FBK.recognised_revenue_idr_amount) AS DECIMAL(18, 2)) AS room_revenue_idr_amount
  FROM
    mart.fact_bookings AS FBK
  INNER JOIN
    mart.dim_date AS DCI
    ON DCI.date_key = FBK.check_in_date_key
  WHERE
    (SELECT RCF.revenue_month_basis FROM meta.report_config AS RCF) = 'check_in'
  GROUP BY
    DCI.month_start_date,
    FBK.hotel_sk
),

room_revenue_by_stay_night AS (
  SELECT
    CAST(DATE_TRUNC('month', NGT.stay_night) AS DATE) AS month_start_date,
    FBK.hotel_sk,
    CAST(SUM(FBK.recognised_revenue_idr_amount / FBK.num_nights) AS DECIMAL(18, 2)) AS room_revenue_idr_amount
  FROM
    mart.fact_bookings AS FBK
  INNER JOIN
    mart.dim_date AS DCI
    ON DCI.date_key = FBK.check_in_date_key
  CROSS JOIN
    LATERAL (
      SELECT
        CAST(DCI.calendar_date + CAST(NIX.night_offset AS INTEGER) AS DATE) AS stay_night
      FROM
        RANGE(FBK.num_nights) AS NIX (night_offset)
    ) AS NGT
  WHERE
    (SELECT RCF.revenue_month_basis FROM meta.report_config AS RCF) = 'stay_night'
    AND FBK.num_nights > 0
  GROUP BY
    CAST(DATE_TRUNC('month', NGT.stay_night) AS DATE),
    FBK.hotel_sk
),

room_revenue_by_month AS (
  SELECT
    RCI.month_start_date,
    RCI.hotel_sk,
    RCI.room_revenue_idr_amount
  FROM
    room_revenue_by_check_in AS RCI
  UNION ALL
  SELECT
    RSN.month_start_date,
    RSN.hotel_sk,
    RSN.room_revenue_idr_amount
  FROM
    room_revenue_by_stay_night AS RSN
),

fnb_revenue_by_month AS (
  SELECT
    DDT.month_start_date,
    FPT.hotel_sk,
    SUM(FPT.total_amount_idr) AS fnb_revenue_idr_amount
  FROM
    mart.fact_pos_transactions AS FPT
  INNER JOIN
    mart.dim_date AS DDT
    ON DDT.date_key = FPT.transaction_date_key
  WHERE
    (SELECT RCF.include_after_extract_pos FROM meta.report_config AS RCF)
    OR NOT FPT.is_after_extract
  GROUP BY
    DDT.month_start_date,
    FPT.hotel_sk
)

SELECT
  -- Grain: month x hotel
  COALESCE(RRM.month_start_date, FRM.month_start_date) AS month_start_date,
  DHO.hotel_name,

  -- Revenue
  COALESCE(RRM.room_revenue_idr_amount, 0) AS room_revenue_idr_amount,
  COALESCE(FRM.fnb_revenue_idr_amount, 0) AS fnb_revenue_idr_amount,
  COALESCE(RRM.room_revenue_idr_amount, 0) + COALESCE(FRM.fnb_revenue_idr_amount, 0) AS total_revenue_idr_amount
FROM
  room_revenue_by_month AS RRM
FULL OUTER JOIN
  fnb_revenue_by_month AS FRM
  ON FRM.month_start_date = RRM.month_start_date
  AND FRM.hotel_sk = RRM.hotel_sk
INNER JOIN
  mart.dim_hotel AS DHO
  ON DHO.hotel_sk = COALESCE(RRM.hotel_sk, FRM.hotel_sk)
WHERE
  COALESCE(RRM.month_start_date, FRM.month_start_date) IS NOT NULL;

CREATE OR REPLACE VIEW mart.rpt_fnb_revenue_per_guest AS
WITH fnb_lines AS (
  SELECT
    DDT.month_start_date,
    FPT.hotel_sk,
    FPT.customer_sk,
    DCU.customer_id,
    FPT.total_amount_idr
  FROM
    mart.fact_pos_transactions AS FPT
  INNER JOIN
    mart.dim_date AS DDT
    ON DDT.date_key = FPT.transaction_date_key
  INNER JOIN
    mart.dim_customer AS DCU
    ON DCU.customer_sk = FPT.customer_sk
  WHERE
    (SELECT RCF.include_after_extract_pos FROM meta.report_config AS RCF)
    OR NOT FPT.is_after_extract
),

fnb_by_month AS (
  SELECT
    FNL.month_start_date,
    FNL.hotel_sk,
    SUM(FNL.total_amount_idr) FILTER (WHERE FNL.customer_sk <> -1) AS known_customer_fnb_revenue_idr_amount,
    SUM(FNL.total_amount_idr) FILTER (WHERE FNL.customer_sk = -1) AS unattributed_fnb_revenue_idr_amount,
    COUNT(DISTINCT FNL.customer_id) FILTER (WHERE FNL.customer_sk <> -1) AS num_fnb_customers
  FROM
    fnb_lines AS FNL
  GROUP BY
    FNL.month_start_date,
    FNL.hotel_sk
),

staying_guests_by_month AS (
  SELECT
    CAST(DATE_TRUNC('month', NGT.stay_night) AS DATE) AS month_start_date,
    FBK.hotel_sk,
    COUNT(DISTINCT DCU.customer_id) AS num_staying_guests
  FROM
    mart.fact_bookings AS FBK
  INNER JOIN
    mart.dim_date AS DCI
    ON DCI.date_key = FBK.check_in_date_key
  INNER JOIN
    mart.dim_customer AS DCU
    ON DCU.customer_sk = FBK.customer_sk
  CROSS JOIN
    LATERAL (
      SELECT
        CAST(DCI.calendar_date + CAST(NIX.night_offset AS INTEGER) AS DATE) AS stay_night
      FROM
        RANGE(FBK.num_nights) AS NIX (night_offset)
    ) AS NGT
  WHERE
    LIST_CONTAINS((SELECT RCF.revenue_statuses FROM meta.report_config AS RCF), FBK.booking_status)
  GROUP BY
    CAST(DATE_TRUNC('month', NGT.stay_night) AS DATE),
    FBK.hotel_sk
)

SELECT
  -- Grain: month x hotel
  FBM.month_start_date,
  DHO.hotel_name,

  -- F&B Revenue
  COALESCE(FBM.known_customer_fnb_revenue_idr_amount, 0) AS known_customer_fnb_revenue_idr_amount,
  COALESCE(FBM.unattributed_fnb_revenue_idr_amount, 0) AS unattributed_fnb_revenue_idr_amount,

  -- Guests and Ratio
  CASE
    WHEN (SELECT RCF.fnb_guest_basis FROM meta.report_config AS RCF) = 'staying_guest'
      THEN COALESCE(SGM.num_staying_guests, 0)
    ELSE FBM.num_fnb_customers
  END AS num_guests,
  CASE
    WHEN (SELECT RCF.fnb_guest_basis FROM meta.report_config AS RCF) = 'staying_guest'
      THEN ROUND(
        (COALESCE(FBM.known_customer_fnb_revenue_idr_amount, 0) + COALESCE(FBM.unattributed_fnb_revenue_idr_amount, 0))
        / NULLIF(SGM.num_staying_guests, 0), 2)
    ELSE ROUND(FBM.known_customer_fnb_revenue_idr_amount / NULLIF(FBM.num_fnb_customers, 0), 2)
  END AS fnb_revenue_per_guest_idr_amount
FROM
  fnb_by_month AS FBM
INNER JOIN
  mart.dim_hotel AS DHO
  ON DHO.hotel_sk = FBM.hotel_sk
LEFT JOIN
  staying_guests_by_month AS SGM
  ON SGM.month_start_date = FBM.month_start_date
  AND SGM.hotel_sk = FBM.hotel_sk;
