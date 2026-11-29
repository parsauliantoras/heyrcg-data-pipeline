-- fact_bookings initial build: one row per booking_id, physically ordered by booking created date (docs/specs §8).
-- The mart table holds only business columns; pipeline-control columns go to meta.fact_bookings_load_state.

CREATE OR REPLACE TABLE mart.fact_bookings AS
SELECT
  -- Booking Identifiers
  FBS.booking_id,
  FBS.customer_sk,
  FBS.hotel_sk,
  FBS.check_in_date_key,
  FBS.check_out_date_key,
  FBS.created_date_key,

  -- Temporal
  FBS.booking_created_at,

  -- Booking Attributes
  FBS.room_type,
  FBS.channel,
  FBS.booking_source,
  FBS.booking_status,
  FBS.currency_code,
  FBS.is_loyalty_member,

  -- Measures
  FBS.num_nights,
  FBS.rate_per_night_amount,
  FBS.discount_percentage,
  FBS.booking_value_idr_amount,
  FBS.revenue_idr_amount,

  -- Data-Quality Flags
  FBS.is_revenue_imputed,
  FBS.is_checkout_repaired,

  -- Audit Columns
  CURRENT_LOCALTIMESTAMP() AS created_at,
  CURRENT_LOCALTIMESTAMP() AS updated_at
FROM
  stg.fact_bookings_source AS FBS
ORDER BY
  FBS.booking_created_at;

ALTER TABLE mart.fact_bookings ADD PRIMARY KEY (booking_id);

INSERT OR REPLACE INTO meta.fact_bookings_load_state (
  booking_id,
  booking_as_of_at,
  source_updated_at,
  row_hash,
  source_revenue_idr_amount,
  discount_percentage,
  is_discount_in_source_total,
  batch_id
)
SELECT
  FBS.booking_id,
  FBS.booking_as_of_at,
  FBS.source_updated_at,
  FBS.row_hash,
  FBS.source_revenue_idr_amount,
  FBS.discount_percentage,
  FBS.is_discount_in_source_total,
  FBS.batch_id
FROM
  stg.fact_bookings_source AS FBS;

-- Planned outcome and performed action per staged booking, read by the merge-count balance check.
CREATE OR REPLACE TABLE stg.merge_outcome AS
SELECT
  STB.booking_id,
  'inserted' AS merge_outcome
FROM
  stg.bookings AS STB;

CREATE OR REPLACE TABLE stg.merge_actions AS
SELECT
  'INSERT' AS merge_action,
  STB.booking_id
FROM
  stg.bookings AS STB;
