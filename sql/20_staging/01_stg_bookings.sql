-- Stage the current batch of bookings: typed, cleaned, deduplicated on booking_id, revenue columns derived.
-- Grain of stg.bookings: one row per booking_id in the batch. Rules and reasons: docs/specs §5.

CREATE OR REPLACE TABLE stg.bookings_typed AS
WITH bookings_batch_raw AS (
  SELECT
    RBK.source_row_no,
    NULLIF(trim(RBK.BookingID), '') AS booking_id,
    NULLIF(trim(RBK.customer_id), '') AS customer_id,
    stg.make_hotel_name(RBK.hotel_name) AS hotel_name,
    TRY_CAST(RBK.CheckInDate AS DATE) AS check_in_date,
    TRY_CAST(RBK.check_out_date AS DATE) AS source_check_out_date,
    TRY_CAST(TRY_CAST(RBK.nights AS DOUBLE) AS INTEGER) AS num_nights,
    TRY_CAST(RBK.created_at AS TIMESTAMP) AS booking_created_at,
    COALESCE(TRY_CAST(RBK.updated_at AS TIMESTAMP), CAST(getvariable('initial_watermark_at') AS TIMESTAMP)) AS source_updated_at,
    NULLIF(trim(RBK.RoomType), '') AS room_type,
    NULLIF(trim(RBK.channel), '') AS channel,
    NULLIF(trim(RBK.BookingSource), '') AS booking_source,
    lower(trim(RBK.booking_status)) AS source_booking_status,
    upper(trim(RBK.Currency)) AS currency_code,
    CASE
      WHEN lower(trim(RBK.is_loyalty_member)) IN ('1', 'true', 'yes') THEN TRUE
      WHEN lower(trim(RBK.is_loyalty_member)) IN ('0', 'false', 'no') THEN FALSE
    END AS is_loyalty_member,
    stg.parse_amount(RBK.RatePerNight) AS rate_per_night_amount,
    TRY_CAST(RBK.discount_pct AS DECIMAL(9, 4)) AS discount_percentage,
    stg.parse_amount(RBK.TotalRevenue_IDR) AS source_revenue_idr_amount,
    (NULLIF(trim(RBK.nights), '') IS NOT NULL AND TRY_CAST(RBK.nights AS DOUBLE) IS NULL)
      OR (NULLIF(trim(RBK.RatePerNight), '') IS NOT NULL AND stg.parse_amount(RBK.RatePerNight) IS NULL)
      OR (NULLIF(trim(RBK.TotalRevenue_IDR), '') IS NOT NULL AND stg.parse_amount(RBK.TotalRevenue_IDR) IS NULL)
      AS has_unparsable_value
  FROM
    raw.bookings AS RBK
  WHERE
    RBK.batch_id = getvariable('batch_id')
),

fx_rate_for_batch AS (
  SELECT
    SFX.currency_code,
    arg_max(SFX.fx_rate, SFX.effective_from) AS fx_rate
  FROM
    stg.seed_fx_rate AS SFX
  WHERE
    SFX.effective_from <= CAST(getvariable('batch_extract_date') AS DATE)
  GROUP BY
    SFX.currency_code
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
  FXB.fx_rate,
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
  ON SSM.source_value = BBR.source_booking_status
LEFT JOIN
  fx_rate_for_batch AS FXB
  ON FXB.currency_code = BBR.currency_code;

CREATE OR REPLACE TABLE stg.bookings AS
WITH bookings_latest_version AS (
  SELECT
    BTY.*,
    ROUND(BTY.rate_per_night_amount * BTY.num_nights * BTY.fx_rate, 2) AS gross_room_revenue_idr_amount
  FROM
    stg.bookings_typed AS BTY
  WHERE
    BTY.version_rank = 1
    AND NOT BTY.is_rejected
),

bookings_with_revenue AS (
  SELECT
    BLV.*,
    ROUND(BLV.gross_room_revenue_idr_amount * (1 - COALESCE(BLV.discount_percentage, 0)), 2) AS net_room_revenue_idr_amount
  FROM
    bookings_latest_version AS BLV
),

bookings_with_filled_revenue AS (
  SELECT
    BWR.*,
    COALESCE(
      BWR.source_revenue_idr_amount,
      CASE
        WHEN BWR.booking_status IN ('cancelled', 'no_show') THEN NULL
        WHEN getvariable('revenue_fill_basis') = 'net' THEN BWR.net_room_revenue_idr_amount
        ELSE BWR.gross_room_revenue_idr_amount
      END
    ) AS revenue_idr_amount
  FROM
    bookings_with_revenue AS BWR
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
  BFR.fx_rate,
  BFR.source_revenue_idr_amount,
  BFR.gross_room_revenue_idr_amount,
  BFR.net_room_revenue_idr_amount,
  BFR.revenue_idr_amount,
  CASE
    WHEN list_contains(getvariable('revenue_statuses'), BFR.booking_status) THEN BFR.revenue_idr_amount
    ELSE 0
  END AS recognised_revenue_idr_amount,

  -- Flags
  BFR.source_revenue_idr_amount IS NULL AND BFR.revenue_idr_amount IS NOT NULL AS is_revenue_imputed,
  BFR.is_checkout_repaired,

  -- Lineage
  getvariable('batch_id') AS batch_id,
  BFR.source_row_no
FROM
  bookings_with_filled_revenue AS BFR;

-- Data-quality issues for this batch's bookings.
INSERT INTO meta.dq_issue (batch_id, source_table, source_row_no, business_key, rule_code, action, detail)
SELECT
  getvariable('batch_id'),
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
  getvariable('batch_id'),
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
  getvariable('batch_id'),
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
  getvariable('batch_id'),
  'bookings',
  STB.source_row_no,
  STB.booking_id,
  'revenue_imputed',
  'repaired',
  'TotalRevenue_IDR missing; filled with ' || getvariable('revenue_fill_basis') || ' room revenue'
FROM
  stg.bookings AS STB
WHERE
  STB.is_revenue_imputed
UNION ALL
SELECT
  getvariable('batch_id'),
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
  getvariable('batch_id'),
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
  getvariable('batch_id'),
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
