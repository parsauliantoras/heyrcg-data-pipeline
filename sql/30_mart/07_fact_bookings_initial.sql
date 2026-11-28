-- fact_bookings initial build: one row per booking_id, physically ordered by booking created date (docs/specs §8).

CREATE OR REPLACE TABLE mart.fact_bookings AS
SELECT
  FBS.booking_id,
  FBS.customer_sk,
  FBS.hotel_sk,
  FBS.check_in_date_key,
  FBS.check_out_date_key,
  FBS.created_date_key,
  FBS.booking_created_at,
  FBS.booking_as_of_at,
  FBS.source_updated_at,
  FBS.room_type,
  FBS.channel,
  FBS.booking_source,
  FBS.booking_status,
  FBS.currency_code,
  FBS.is_loyalty_member,
  FBS.num_nights,
  FBS.rate_per_night_amount,
  FBS.discount_percentage,
  FBS.source_revenue_idr_amount,
  FBS.revenue_idr_amount,
  FBS.recognised_revenue_idr_amount,
  FBS.is_discount_in_source_total,
  FBS.is_revenue_imputed,
  FBS.is_checkout_repaired,
  FBS.row_hash,
  FBS.batch_id,
  CURRENT_LOCALTIMESTAMP() AS created_at,
  CURRENT_LOCALTIMESTAMP() AS updated_at
FROM
  stg.fact_bookings_source AS FBS
ORDER BY
  FBS.booking_created_at;

ALTER TABLE mart.fact_bookings ADD PRIMARY KEY (booking_id);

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

-- Discount basis of every initial booking, for the per-row rule on later batches.
INSERT OR REPLACE INTO meta.booking_revenue_basis (
  booking_id,
  source_revenue_idr_amount,
  discount_percentage,
  is_discount_in_source_total,
  batch_id
)
SELECT
  STB.booking_id,
  STB.source_revenue_idr_amount,
  STB.discount_percentage,
  STB.is_discount_in_source_total,
  STB.batch_id
FROM
  stg.bookings AS STB;
