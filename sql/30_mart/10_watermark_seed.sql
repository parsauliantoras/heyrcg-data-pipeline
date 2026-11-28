-- Seed one watermark per source at the brief's start value (docs/specs §7.2).
INSERT OR REPLACE INTO meta.watermark (source, watermark_at, created_at, updated_at)
SELECT
  SRC.source,
  CAST(getvariable('initial_watermark_at') AS TIMESTAMP) AS watermark_at,
  current_localtimestamp() AS created_at,
  current_localtimestamp() AS updated_at
FROM
  (VALUES ('bookings'), ('customers'), ('pos_transactions')) AS SRC (source);
