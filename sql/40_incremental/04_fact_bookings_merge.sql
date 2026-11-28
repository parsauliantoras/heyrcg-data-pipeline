-- fact_bookings MERGE on booking_id (docs/specs §7.3). A matched row is updated only when the source is
-- newer AND its content differs, so a replay changes nothing. A newer row with the same content only moves
-- source_updated_at forward, so a later-arriving older row can never overwrite it. One outcome per booking.

CREATE OR REPLACE TABLE stg.merge_outcome AS
SELECT
  FBS.booking_id,
  CASE
    WHEN FBK.booking_id IS NULL THEN 'inserted'
    WHEN FBS.row_hash IS NOT DISTINCT FROM FBK.row_hash AND FBS.source_updated_at > FBK.source_updated_at THEN 'refreshed'
    WHEN FBS.row_hash IS NOT DISTINCT FROM FBK.row_hash THEN 'skipped_unchanged'
    WHEN FBS.source_updated_at > FBK.source_updated_at THEN 'updated'
    ELSE 'skipped_stale'
  END AS merge_outcome
FROM
  stg.fact_bookings_source AS FBS
LEFT JOIN
  mart.fact_bookings AS FBK
  ON FBK.booking_id = FBS.booking_id;

INSERT INTO meta.dq_issue (batch_id, source_table, source_row_no, business_key, rule_code, action, detail)
SELECT
  getvariable('batch_id'),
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
USING stg.fact_bookings_source AS FBS
ON FBK.booking_id = FBS.booking_id
WHEN MATCHED
  AND FBS.source_updated_at > FBK.source_updated_at
  AND FBS.row_hash IS DISTINCT FROM FBK.row_hash
  THEN UPDATE SET
    customer_sk = FBS.customer_sk,
    hotel_sk = FBS.hotel_sk,
    check_in_date_key = FBS.check_in_date_key,
    check_out_date_key = FBS.check_out_date_key,
    created_date_key = FBS.created_date_key,
    booking_created_at = FBS.booking_created_at,
    booking_as_of_at = FBS.booking_as_of_at,
    source_updated_at = FBS.source_updated_at,
    room_type = FBS.room_type,
    channel = FBS.channel,
    booking_source = FBS.booking_source,
    booking_status = FBS.booking_status,
    currency_code = FBS.currency_code,
    is_loyalty_member = FBS.is_loyalty_member,
    num_nights = FBS.num_nights,
    rate_per_night_amount = FBS.rate_per_night_amount,
    discount_percentage = FBS.discount_percentage,
    fx_rate = FBS.fx_rate,
    source_revenue_idr_amount = FBS.source_revenue_idr_amount,
    gross_room_revenue_idr_amount = FBS.gross_room_revenue_idr_amount,
    net_room_revenue_idr_amount = FBS.net_room_revenue_idr_amount,
    revenue_idr_amount = FBS.revenue_idr_amount,
    recognised_revenue_idr_amount = FBS.recognised_revenue_idr_amount,
    is_revenue_imputed = FBS.is_revenue_imputed,
    is_checkout_repaired = FBS.is_checkout_repaired,
    row_hash = FBS.row_hash,
    batch_id = FBS.batch_id,
    updated_at = current_localtimestamp()
WHEN MATCHED
  AND FBS.source_updated_at > FBK.source_updated_at
  THEN UPDATE SET
    source_updated_at = FBS.source_updated_at
WHEN NOT MATCHED THEN INSERT (
  booking_id, customer_sk, hotel_sk, check_in_date_key, check_out_date_key, created_date_key,
  booking_created_at, booking_as_of_at, source_updated_at, room_type, channel, booking_source, booking_status, currency_code,
  is_loyalty_member, num_nights, rate_per_night_amount, discount_percentage, fx_rate, source_revenue_idr_amount,
  gross_room_revenue_idr_amount, net_room_revenue_idr_amount, revenue_idr_amount, recognised_revenue_idr_amount,
  is_revenue_imputed, is_checkout_repaired, row_hash, batch_id, created_at, updated_at
) VALUES (
  FBS.booking_id, FBS.customer_sk, FBS.hotel_sk, FBS.check_in_date_key, FBS.check_out_date_key, FBS.created_date_key,
  FBS.booking_created_at, FBS.booking_as_of_at, FBS.source_updated_at, FBS.room_type, FBS.channel, FBS.booking_source, FBS.booking_status,
  FBS.currency_code, FBS.is_loyalty_member, FBS.num_nights, FBS.rate_per_night_amount, FBS.discount_percentage,
  FBS.fx_rate, FBS.source_revenue_idr_amount, FBS.gross_room_revenue_idr_amount, FBS.net_room_revenue_idr_amount,
  FBS.revenue_idr_amount, FBS.recognised_revenue_idr_amount, FBS.is_revenue_imputed, FBS.is_checkout_repaired,
  FBS.row_hash, FBS.batch_id, current_localtimestamp(), current_localtimestamp()
)
-- What the MERGE really did; the pipeline stores it in stg.merge_actions and check 07 compares it with
-- stg.merge_outcome, so a wrong guard fails the batch instead of being reported as planned.
RETURNING
  merge_action,
  booking_id;
