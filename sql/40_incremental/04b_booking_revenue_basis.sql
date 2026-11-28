-- Keep the discount basis of applied bookings (inserted or updated) for the per-row rule on later batches.
-- Only this batch's rows are written, so the cost does not grow with the fact table.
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
  stg.bookings AS STB
INNER JOIN
  stg.merge_outcome AS MOU
  ON MOU.booking_id = STB.booking_id
WHERE
  MOU.merge_outcome IN ('inserted', 'updated');
