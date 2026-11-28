-- Every staged booking of the batch has exactly one outcome:
-- inserted + updated + skipped_stale + skipped_unchanged = staged bookings.
SELECT
  (SELECT COUNT(*) FROM stg.merge_outcome) AS num_outcomes,
  (SELECT COUNT(*) FROM stg.bookings) AS num_staged
WHERE
  (SELECT COUNT(*) FROM stg.merge_outcome) <> (SELECT COUNT(*) FROM stg.bookings)
  OR (SELECT COUNT(DISTINCT MOU.booking_id) FROM stg.merge_outcome AS MOU) <> (SELECT COUNT(*) FROM stg.merge_outcome);
