-- Seed one watermark per source at the brief's start value (docs/specs §7.2).
INSERT OR REPLACE INTO meta.watermark (source, watermark_at, created_at, updated_at)
SELECT
  SRC.source,
  CAST(GETVARIABLE('initial_watermark_at') AS TIMESTAMP) AS watermark_at,
  CURRENT_LOCALTIMESTAMP() AS created_at,
  CURRENT_LOCALTIMESTAMP() AS updated_at
FROM
  (VALUES ('bookings'), ('customers'), ('pos_transactions')) AS SRC (source);
