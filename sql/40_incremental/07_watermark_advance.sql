-- Move each watermark to the latest applied updated_at; never backward (docs/specs §7.2).
-- The watermark records progress; it never decides whether a row is applied.
-- pos_transactions has no updated_at in the source, so its watermark stays at the seed value.
UPDATE meta.watermark AS WMK
SET
  watermark_at = greatest(WMK.watermark_at, APL.max_applied_at),
  updated_at = current_localtimestamp()
FROM
  (
    SELECT
      'bookings' AS source,
      max(STB.source_updated_at) AS max_applied_at
    FROM
      stg.bookings AS STB
    INNER JOIN
      stg.merge_outcome AS MOU
      ON MOU.booking_id = STB.booking_id
    WHERE
      MOU.merge_outcome IN ('inserted', 'updated')
    UNION ALL
    SELECT
      'customers' AS source,
      max(CAE.event_at) AS max_applied_at
    FROM
      stg.customer_applied_events AS CAE
  ) AS APL
WHERE
  WMK.source = APL.source
  AND APL.max_applied_at IS NOT NULL;
