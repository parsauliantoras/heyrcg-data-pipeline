-- Stage the current batch of bookings: typed, cleaned, deduplicated on booking_id, revenue columns derived.
-- Grain of stg.bookings: one row per booking_id in the batch. Rules and reasons: docs/specs §5.

CREATE OR REPLACE TABLE stg.bookings_typed AS
WITH bookings_batch_raw AS (
  SELECT
    RBK.source_row_no,
    NULLIF(TRIM(RBK.BookingID), '') AS booking_id,
    NULLIF(TRIM(RBK.customer_id), '') AS customer_id,
    stg.make_hotel_name(RBK.hotel_name) AS hotel_name,
    TRY_CAST(RBK.CheckInDate AS DATE) AS check_in_date,
    TRY_CAST(RBK.check_out_date AS DATE) AS source_check_out_date,
    TRY_CAST(TRY_CAST(RBK.nights AS DOUBLE) AS INTEGER) AS num_nights,
    TRY_CAST(RBK.created_at AS TIMESTAMP) AS booking_created_at,
    COALESCE(TRY_CAST(RBK.updated_at AS TIMESTAMP), CAST(GETVARIABLE('initial_watermark_at') AS TIMESTAMP)) AS source_updated_at,
    NULLIF(TRIM(RBK.RoomType), '') AS room_type,
    NULLIF(TRIM(RBK.channel), '') AS channel,
    NULLIF(TRIM(RBK.BookingSource), '') AS booking_source,
    LOWER(TRIM(RBK.booking_status)) AS source_booking_status,
    UPPER(TRIM(RBK.Currency)) AS currency_code,
    CASE
      WHEN LOWER(TRIM(RBK.is_loyalty_member)) IN ('1', 'true', 'yes') THEN TRUE
      WHEN LOWER(TRIM(RBK.is_loyalty_member)) IN ('0', 'false', 'no') THEN FALSE
    END AS is_loyalty_member,
    stg.parse_amount(RBK.RatePerNight) AS rate_per_night_amount,
    TRY_CAST(RBK.discount_pct AS DECIMAL(9, 4)) AS discount_percentage,
    stg.parse_amount(RBK.TotalRevenue_IDR) AS source_revenue_idr_amount,
    (NULLIF(TRIM(RBK.nights), '') IS NOT NULL AND TRY_CAST(RBK.nights AS DOUBLE) IS NULL)
      OR (NULLIF(TRIM(RBK.RatePerNight), '') IS NOT NULL AND stg.parse_amount(RBK.RatePerNight) IS NULL)
      OR (NULLIF(TRIM(RBK.TotalRevenue_IDR), '') IS NOT NULL AND stg.parse_amount(RBK.TotalRevenue_IDR) IS NULL)
      AS has_unparsable_value
  FROM
    raw.bookings AS RBK
  WHERE
    RBK.batch_id = GETVARIABLE('batch_id')
)

SELECT
  -- Booking Identifiers
  BBR.booking_id,
  BBR.customer_id,
  stg.make_hotel_id(BBR.hotel_name) AS hotel_id,
  BBR.hotel_name,
  BBR.source_row_no,

  -- Stay Dates
  BBR.check_in_date,
  CASE
    WHEN BBR.source_check_out_date < BBR.check_in_date THEN BBR.check_in_date + BBR.num_nights
    ELSE BBR.source_check_out_date
  END AS check_out_date,
  BBR.source_check_out_date,
  BBR.num_nights,
  BBR.booking_created_at,
  BBR.source_updated_at,

  -- Booking Attributes
  BBR.room_type,
  BBR.channel,
  BBR.booking_source,
  BBR.source_booking_status,
  COALESCE(SSM.booking_status, 'unknown') AS booking_status,
  BBR.currency_code,
  BBR.is_loyalty_member,

  -- Pricing
  BBR.rate_per_night_amount,
  BBR.discount_percentage,
  BBR.source_revenue_idr_amount,

  -- Flags
  BBR.source_check_out_date < BBR.check_in_date AS is_checkout_repaired,
  SSM.booking_status IS NULL AS is_status_unmapped,
  BBR.has_unparsable_value,
  BBR.booking_id IS NULL OR BBR.check_in_date IS NULL AS is_rejected,
  -- Rejected rows are ranked apart, so a newer unusable row never hides the valid one.
  ROW_NUMBER() OVER (
    PARTITION BY BBR.booking_id, (BBR.booking_id IS NULL OR BBR.check_in_date IS NULL)
    ORDER BY BBR.source_updated_at DESC NULLS LAST, BBR.source_row_no DESC
  ) AS version_rank
FROM
  bookings_batch_raw AS BBR
LEFT JOIN
  stg.seed_status_map AS SSM
  ON SSM.source_value = BBR.source_booking_status;

CREATE OR REPLACE TABLE stg.bookings AS
WITH bookings_latest_version AS (
  SELECT
    BTY.*
  FROM
    stg.bookings_typed AS BTY
  WHERE
    BTY.version_rank = 1
    AND NOT BTY.is_rejected
),

bookings_with_discount_basis AS (
  -- Does the source total already include the discount? (hiring team: the raw file's totals are a source bug.)
  -- Measured on IDR rows, where no FX is needed: the raw file never applies it (1,475 of 1,475); new delta bookings
  -- always do; a resent booking with the same total and discount carries the old value. No FX is used anywhere.
  SELECT
    BLV.*,
    CASE
      WHEN BLV.source_revenue_idr_amount IS NULL THEN NULL
      WHEN GETVARIABLE('batch_id') = GETVARIABLE('initial_batch_id') THEN FALSE
      WHEN PRV.booking_id IS NOT NULL
        AND PRV.source_revenue_idr_amount IS NOT DISTINCT FROM BLV.source_revenue_idr_amount
        AND PRV.discount_percentage IS NOT DISTINCT FROM BLV.discount_percentage
        THEN PRV.is_discount_in_source_total
      ELSE TRUE
    END AS is_discount_in_source_total
  FROM
    bookings_latest_version AS BLV
  LEFT JOIN
    meta.fact_bookings_load_state AS PRV
    ON PRV.booking_id = BLV.booking_id
),

bookings_with_filled_revenue AS (
  -- revenue_basis 'net' (default): the source total, discounted when the discount is not in it yet.
  -- 'as_given': the source total unchanged. A missing total is computed only for IDR (rate x nights, no FX needed);
  -- a missing non-IDR total stays NULL (flagged), and no revenue is invented for cancelled or no-show bookings.
  SELECT
    BDB.*,
    CASE
      WHEN BDB.source_revenue_idr_amount IS NOT NULL
        AND (GETVARIABLE('revenue_basis') = 'as_given' OR BDB.is_discount_in_source_total)
        THEN BDB.source_revenue_idr_amount
      WHEN BDB.source_revenue_idr_amount IS NOT NULL
        THEN ROUND(BDB.source_revenue_idr_amount * (1 - COALESCE(BDB.discount_percentage, 0)), 2)
      WHEN BDB.booking_status IN ('cancelled', 'no_show') THEN NULL
      WHEN BDB.currency_code = 'IDR' AND GETVARIABLE('revenue_basis') = 'as_given'
        THEN ROUND(BDB.rate_per_night_amount * BDB.num_nights, 2)
      WHEN BDB.currency_code = 'IDR'
        THEN ROUND(BDB.rate_per_night_amount * BDB.num_nights * (1 - COALESCE(BDB.discount_percentage, 0)), 2)
    END AS booking_value_idr_amount
  FROM
    bookings_with_discount_basis AS BDB
)

SELECT
  -- Booking Identifiers
  BFR.booking_id,
  BFR.customer_id,
  BFR.hotel_id,
  BFR.hotel_name,

  -- Stay Dates
  BFR.check_in_date,
  BFR.check_out_date,
  BFR.source_check_out_date,
  BFR.num_nights,
  BFR.booking_created_at,
  BFR.source_updated_at,

  -- Booking Attributes
  BFR.room_type,
  BFR.channel,
  BFR.booking_source,
  BFR.booking_status,
  BFR.currency_code,
  BFR.is_loyalty_member,

  -- Pricing and Revenue
  BFR.rate_per_night_amount,
  BFR.discount_percentage,
  BFR.source_revenue_idr_amount,
  BFR.booking_value_idr_amount,
  -- Final revenue: the booking value for revenue statuses, 0 for cancelled / no-show (hiring team).
  CASE
    WHEN LIST_CONTAINS(GETVARIABLE('revenue_statuses'), BFR.booking_status) THEN BFR.booking_value_idr_amount
    ELSE 0
  END AS revenue_idr_amount,

  -- Flags
  BFR.is_discount_in_source_total,
  BFR.source_revenue_idr_amount IS NULL AND BFR.booking_value_idr_amount IS NOT NULL AS is_revenue_imputed,
  BFR.is_checkout_repaired,

  -- Lineage
  GETVARIABLE('batch_id') AS batch_id,
  BFR.source_row_no
FROM
  bookings_with_filled_revenue AS BFR;

-- Data-quality issues for this batch's bookings.
INSERT INTO meta.dq_issue (batch_id, source_table, source_row_no, business_key, rule_code, action, detail)
SELECT
  GETVARIABLE('batch_id'),
  'bookings',
  BTY.source_row_no,
  BTY.booking_id,
  'missing_business_key',
  'rejected',
  'booking_id or check-in date missing or unparsable'
FROM
  stg.bookings_typed AS BTY
WHERE
  BTY.is_rejected
UNION ALL
SELECT
  GETVARIABLE('batch_id'),
  'bookings',
  BTY.source_row_no,
  BTY.booking_id,
  'booking_deduplicated',
  'deduplicated',
  'a newer row for this booking_id exists in the batch'
FROM
  stg.bookings_typed AS BTY
WHERE
  BTY.version_rank > 1
  AND NOT BTY.is_rejected
UNION ALL
SELECT
  GETVARIABLE('batch_id'),
  'bookings',
  STB.source_row_no,
  STB.booking_id,
  'checkout_before_checkin',
  'repaired',
  'check_out_date set to check_in_date + nights; source value ' || CAST(STB.source_check_out_date AS VARCHAR)
FROM
  stg.bookings AS STB
WHERE
  STB.is_checkout_repaired
UNION ALL
SELECT
  GETVARIABLE('batch_id'),
  'bookings',
  STB.source_row_no,
  STB.booking_id,
  'revenue_imputed',
  'repaired',
  'TotalRevenue_IDR missing; IDR booking, computed as rate x nights (' || GETVARIABLE('revenue_basis') || ')'
FROM
  stg.bookings AS STB
WHERE
  STB.is_revenue_imputed
UNION ALL
SELECT
  GETVARIABLE('batch_id'),
  'bookings',
  STB.source_row_no,
  STB.booking_id,
  'revenue_missing_no_fx',
  'flagged',
  'TotalRevenue_IDR missing for a ' || STB.currency_code || ' booking; revenue left NULL (no FX table supplied)'
FROM
  stg.bookings AS STB
WHERE
  STB.booking_value_idr_amount IS NULL
  AND STB.source_revenue_idr_amount IS NULL
  AND STB.booking_status NOT IN ('cancelled', 'no_show')
UNION ALL
SELECT
  GETVARIABLE('batch_id'),
  'bookings',
  BTY.source_row_no,
  BTY.booking_id,
  'unmapped_status',
  'flagged',
  'status value not in seeds/status_map.csv: ' || COALESCE(BTY.source_booking_status, 'NULL')
FROM
  stg.bookings_typed AS BTY
WHERE
  BTY.is_status_unmapped
  AND BTY.version_rank = 1
UNION ALL
SELECT
  GETVARIABLE('batch_id'),
  'bookings',
  BTY.source_row_no,
  BTY.booking_id,
  'unparsable_value',
  'flagged',
  'nights, rate or revenue could not be parsed; stored as NULL'
FROM
  stg.bookings_typed AS BTY
WHERE
  BTY.has_unparsable_value
  AND BTY.version_rank = 1
UNION ALL
SELECT
  GETVARIABLE('batch_id'),
  'bookings',
  STB.source_row_no,
  STB.booking_id,
  'possible_duplicate_booking',
  'flagged',
  'same customer, hotel and stay dates as another booking_id'
FROM
  stg.bookings AS STB
WHERE
  EXISTS (
    SELECT
      1
    FROM
      stg.bookings AS DUP
    WHERE
      DUP.customer_id = STB.customer_id
      AND DUP.hotel_id = STB.hotel_id
      AND DUP.check_in_date = STB.check_in_date
      AND DUP.check_out_date = STB.check_out_date
      AND DUP.booking_id <> STB.booking_id
  );
