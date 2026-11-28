-- The fact_bookings MERGE source has one row per booking_id (DuckDB MERGE silently applies one of
-- several matching source rows; measured in the design spike).
SELECT
  FBS.booking_id,
  COUNT(*) AS num_rows
FROM
  stg.fact_bookings_source AS FBS
GROUP BY
  FBS.booking_id
HAVING
  COUNT(*) > 1;
