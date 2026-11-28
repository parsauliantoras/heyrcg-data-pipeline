-- Per batch and source: raw rows = staged + rejected + deduplicated. Anything else means a silent loss.
-- Written for the current batch at staging time and kept per batch, so a batch with every row rejected is still
-- reported. Merge-level skips (stale updates) are 'skipped', not 'rejected': those rows were staged.
DELETE FROM meta.batch_reconciliation
WHERE
  batch_id = getvariable('batch_id');

INSERT INTO meta.batch_reconciliation (
  batch_id,
  source_table,
  num_raw,
  num_staged,
  num_rejected,
  num_deduplicated,
  is_balanced
)
WITH raw_row_counts AS (
  SELECT
    'bookings' AS source_table,
    COUNT(*) AS num_raw
  FROM
    raw.bookings AS RBK
  WHERE
    RBK.batch_id = getvariable('batch_id')
  UNION ALL
  SELECT
    'customers',
    COUNT(*)
  FROM
    raw.customers AS RCU
  WHERE
    RCU.batch_id = getvariable('batch_id')
  UNION ALL
  SELECT
    'pos_transactions',
    COUNT(*)
  FROM
    raw.pos_transactions AS RPT
  WHERE
    RPT.batch_id = getvariable('batch_id')
),

staged_row_counts AS (
  SELECT
    'bookings' AS source_table,
    COUNT(*) AS num_staged
  FROM
    stg.bookings AS STB
  UNION ALL
  SELECT
    'customers',
    COUNT(*)
  FROM
    stg.customers AS STC
  UNION ALL
  SELECT
    'pos_transactions',
    COUNT(*)
  FROM
    stg.pos_transactions AS STP
),

dq_row_counts AS (
  SELECT
    DQI.source_table,
    COUNT(*) FILTER (WHERE DQI.action = 'rejected') AS num_rejected,
    COUNT(*) FILTER (WHERE DQI.action = 'deduplicated') AS num_deduplicated
  FROM
    meta.dq_issue AS DQI
  WHERE
    DQI.batch_id = getvariable('batch_id')
  GROUP BY
    DQI.source_table
)

SELECT
  getvariable('batch_id') AS batch_id,
  RRC.source_table,
  RRC.num_raw,
  COALESCE(SRC.num_staged, 0) AS num_staged,
  COALESCE(DRC.num_rejected, 0) AS num_rejected,
  COALESCE(DRC.num_deduplicated, 0) AS num_deduplicated,
  RRC.num_raw = COALESCE(SRC.num_staged, 0) + COALESCE(DRC.num_rejected, 0) + COALESCE(DRC.num_deduplicated, 0)
    AS is_balanced
FROM
  raw_row_counts AS RRC
LEFT JOIN
  staged_row_counts AS SRC
  ON SRC.source_table = RRC.source_table
LEFT JOIN
  dq_row_counts AS DRC
  ON DRC.source_table = RRC.source_table
WHERE
  RRC.num_raw > 0;

CREATE OR REPLACE VIEW meta.v_batch_reconciliation AS
SELECT
  BRC.batch_id,
  BRC.source_table,
  BRC.num_raw,
  BRC.num_staged,
  BRC.num_rejected,
  BRC.num_deduplicated,
  BRC.is_balanced
FROM
  meta.batch_reconciliation AS BRC;
