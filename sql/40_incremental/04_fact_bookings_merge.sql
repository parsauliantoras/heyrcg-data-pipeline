-- fact_bookings MERGE on booking_id (docs/specs §7.3). The decision uses meta.fact_bookings_load_state
-- (source_updated_at, row_hash), so the mart holds only business columns. A matched row is updated only when the
-- source is newer AND its content differs; a replay changes nothing. A newer row with the same content only moves
-- the stored source_updated_at forward (04b), so an older row that arrives later is stale. One outcome per booking.

CREATE OR REPLACE TABLE stg.merge_outcome AS
SELECT
  FBS.booking_id,
  CASE
    WHEN LST.booking_id IS NULL THEN 'inserted'
    WHEN FBS.row_hash IS NOT DISTINCT FROM LST.row_hash AND FBS.source_updated_at > LST.source_updated_at THEN 'refreshed'
    WHEN FBS.row_hash IS NOT DISTINCT FROM LST.row_hash THEN 'skipped_unchanged'
    WHEN FBS.source_updated_at > LST.source_updated_at THEN 'updated'
    ELSE 'skipped_stale'
  END AS merge_outcome
FROM
  stg.fact_bookings_source AS FBS
LEFT JOIN
  meta.fact_bookings_load_state AS LST
  ON LST.booking_id = FBS.booking_id;

INSERT INTO meta.dq_issue (batch_id, source_table, source_row_no, business_key, rule_code, action, detail)
SELECT
  GETVARIABLE('batch_id'),
  'bookings',
  STB.source_row_no,
  STB.booking_id,
  'stale_update',
  'skipped',
  'updated_at ' || CAST(STB.source_updated_at AS VARCHAR) || ' is not newer than the stored version'
FROM
  stg.merge_outcome AS MOU
INNER JOIN
  stg.bookings AS STB
  ON STB.booking_id = MOU.booking_id
WHERE
  MOU.merge_outcome = 'skipped_stale';

MERGE INTO mart.fact_bookings AS FBK
USING (
  SELECT
    FBS.*,
    MOU.merge_outcome
  FROM
    stg.fact_bookings_source AS FBS
  INNER JOIN
    stg.merge_outcome AS MOU
    ON MOU.booking_id = FBS.booking_id
) AS SRC
ON FBK.booking_id = SRC.booking_id
WHEN MATCHED
  AND SRC.merge_outcome = 'updated'
  THEN UPDATE SET
    customer_sk = SRC.customer_sk,
    hotel_sk = SRC.hotel_sk,
    check_in_date_key = SRC.check_in_date_key,
    check_out_date_key = SRC.check_out_date_key,
    created_date_key = SRC.created_date_key,
    booking_created_at = SRC.booking_created_at,
    room_type = SRC.room_type,
    channel = SRC.channel,
    booking_source = SRC.booking_source,
    booking_status = SRC.booking_status,
    currency_code = SRC.currency_code,
    is_loyalty_member = SRC.is_loyalty_member,
    num_nights = SRC.num_nights,
    rate_per_night_amount = SRC.rate_per_night_amount,
    discount_percentage = SRC.discount_percentage,
    booking_value_idr_amount = SRC.booking_value_idr_amount,
    revenue_idr_amount = SRC.revenue_idr_amount,
    is_revenue_imputed = SRC.is_revenue_imputed,
    is_checkout_repaired = SRC.is_checkout_repaired,
    updated_at = CURRENT_LOCALTIMESTAMP()
WHEN NOT MATCHED THEN INSERT (
  booking_id,
  customer_sk,
  hotel_sk,
  check_in_date_key,
  check_out_date_key,
  created_date_key,
  booking_created_at,
  room_type,
  channel,
  booking_source,
  booking_status,
  currency_code,
  is_loyalty_member,
  num_nights,
  rate_per_night_amount,
  discount_percentage,
  booking_value_idr_amount,
  revenue_idr_amount,
  is_revenue_imputed,
  is_checkout_repaired,
  created_at,
  updated_at
) VALUES (
  SRC.booking_id,
  SRC.customer_sk,
  SRC.hotel_sk,
  SRC.check_in_date_key,
  SRC.check_out_date_key,
  SRC.created_date_key,
  SRC.booking_created_at,
  SRC.room_type,
  SRC.channel,
  SRC.booking_source,
  SRC.booking_status,
  SRC.currency_code,
  SRC.is_loyalty_member,
  SRC.num_nights,
  SRC.rate_per_night_amount,
  SRC.discount_percentage,
  SRC.booking_value_idr_amount,
  SRC.revenue_idr_amount,
  SRC.is_revenue_imputed,
  SRC.is_checkout_repaired,
  CURRENT_LOCALTIMESTAMP(),
  CURRENT_LOCALTIMESTAMP()
)
-- What the MERGE really did; the pipeline stores it in stg.merge_actions and check 07 compares it with
-- stg.merge_outcome, so a wrong guard fails the batch instead of being reported as planned.
RETURNING
  merge_action,
  booking_id;
