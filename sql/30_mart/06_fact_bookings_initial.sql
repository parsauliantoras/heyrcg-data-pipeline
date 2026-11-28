-- fact_bookings: one row per booking_id. stg.fact_bookings_source is the single definition of a fact row,
-- used by the initial build here and by the incremental MERGE (sql/40_incremental).
-- customer_sk = the customer version valid at booking created_at (docs/specs §6).

CREATE OR REPLACE VIEW stg.fact_bookings_source AS
SELECT
  -- Booking Identifiers
  STB.booking_id,
  COALESCE(DCU.customer_sk, -1) AS customer_sk,
  COALESCE(DHO.hotel_sk, -1) AS hotel_sk,
  COALESCE(DCI.date_key, -1) AS check_in_date_key,
  COALESCE(DCO.date_key, -1) AS check_out_date_key,
  COALESCE(DCR.date_key, -1) AS created_date_key,

  -- Temporal
  STB.booking_created_at,
  STB.source_updated_at,

  -- Booking Attributes
  STB.room_type,
  STB.channel,
  STB.booking_source,
  STB.booking_status,
  STB.currency_code,
  STB.is_loyalty_member,

  -- Measures
  STB.num_nights,
  STB.rate_per_night_amount,
  STB.discount_percentage,
  STB.fx_rate,
  STB.source_revenue_idr_amount,
  STB.gross_room_revenue_idr_amount,
  STB.net_room_revenue_idr_amount,
  STB.revenue_idr_amount,
  STB.recognised_revenue_idr_amount,

  -- Flags
  STB.is_revenue_imputed,
  STB.is_checkout_repaired,

  -- Change Detection (business columns only; surrogate keys are re-keyed separately)
  md5(concat_ws('|',
    STB.customer_id, STB.hotel_id, STB.check_in_date, STB.check_out_date, STB.booking_created_at,
    STB.room_type, STB.channel, STB.booking_source, STB.booking_status, STB.currency_code,
    COALESCE(CAST(STB.is_loyalty_member AS VARCHAR), 'null'), STB.num_nights, STB.rate_per_night_amount,
    COALESCE(CAST(STB.discount_percentage AS VARCHAR), 'null'), STB.fx_rate,
    COALESCE(CAST(STB.source_revenue_idr_amount AS VARCHAR), 'null'), STB.revenue_idr_amount,
    STB.recognised_revenue_idr_amount
  )) AS row_hash,

  -- Lineage
  STB.batch_id
FROM
  stg.bookings AS STB
LEFT JOIN
  mart.dim_customer AS DCU
  ON DCU.customer_id = STB.customer_id
  AND DCU.valid_from <= COALESCE(STB.booking_created_at, CAST(STB.check_in_date AS TIMESTAMP))
  AND COALESCE(STB.booking_created_at, CAST(STB.check_in_date AS TIMESTAMP)) < DCU.valid_to
LEFT JOIN
  mart.dim_hotel AS DHO
  ON DHO.hotel_id = STB.hotel_id
LEFT JOIN
  mart.dim_date AS DCI
  ON DCI.calendar_date = STB.check_in_date
LEFT JOIN
  mart.dim_date AS DCO
  ON DCO.calendar_date = STB.check_out_date
LEFT JOIN
  mart.dim_date AS DCR
  ON DCR.calendar_date = CAST(STB.booking_created_at AS DATE);

CREATE OR REPLACE TABLE mart.fact_bookings AS
SELECT
  FBS.*,
  current_localtimestamp() AS created_at,
  current_localtimestamp() AS updated_at
FROM
  stg.fact_bookings_source AS FBS
ORDER BY
  FBS.booking_created_at;

ALTER TABLE mart.fact_bookings ADD PRIMARY KEY (booking_id);

-- Outcome per staged booking, read by the merge-count balance check.
CREATE OR REPLACE TABLE stg.merge_outcome AS
SELECT
  STB.booking_id,
  'inserted' AS merge_outcome
FROM
  stg.bookings AS STB;
