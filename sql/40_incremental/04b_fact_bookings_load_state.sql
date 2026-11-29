-- Keep the pipeline-control state of applied bookings (inserted, updated, or refreshed: newer with the same
-- content). Only this batch's rows are written, so the cost does not grow with the fact table.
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
  stg.fact_bookings_source AS FBS
INNER JOIN
  stg.merge_outcome AS MOU
  ON MOU.booking_id = FBS.booking_id
WHERE
  MOU.merge_outcome IN ('inserted', 'updated', 'refreshed');
