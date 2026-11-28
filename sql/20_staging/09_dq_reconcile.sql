-- Per batch and source: raw rows = staged + rejected + deduplicated. Anything else means a silent loss.
-- Staging keeps only the current batch, so the view covers the batches still in staging.
CREATE OR REPLACE VIEW meta.v_batch_reconciliation AS
WITH raw_row_counts AS (
  SELECT 'bookings' AS source_table, RBK.batch_id, COUNT(*) AS num_raw FROM raw.bookings AS RBK GROUP BY RBK.batch_id
  UNION ALL
  SELECT 'customers', RCU.batch_id, COUNT(*) FROM raw.customers AS RCU GROUP BY RCU.batch_id
  UNION ALL
  SELECT 'pos_transactions', RPT.batch_id, COUNT(*) FROM raw.pos_transactions AS RPT GROUP BY RPT.batch_id
),

staged_row_counts AS (
  SELECT 'bookings' AS source_table, STB.batch_id, COUNT(*) AS num_staged FROM stg.bookings AS STB GROUP BY STB.batch_id
  UNION ALL
  SELECT 'customers', STC.batch_id, COUNT(*) FROM stg.customers AS STC GROUP BY STC.batch_id
  UNION ALL
  SELECT 'pos_transactions', STP.batch_id, COUNT(*) FROM stg.pos_transactions AS STP GROUP BY STP.batch_id
),

dq_row_counts AS (
  SELECT
    DQI.source_table,
    DQI.batch_id,
    COUNT(*) FILTER (WHERE DQI.action = 'rejected') AS num_rejected,
    COUNT(*) FILTER (WHERE DQI.action = 'deduplicated') AS num_deduplicated
  FROM
    meta.dq_issue AS DQI
  GROUP BY
    DQI.source_table,
    DQI.batch_id
)

SELECT
  RRC.batch_id,
  RRC.source_table,
  RRC.num_raw,
  COALESCE(SRC.num_staged, 0) AS num_staged,
  COALESCE(DRC.num_rejected, 0) AS num_rejected,
  COALESCE(DRC.num_deduplicated, 0) AS num_deduplicated,
  RRC.num_raw = COALESCE(SRC.num_staged, 0) + COALESCE(DRC.num_rejected, 0) + COALESCE(DRC.num_deduplicated, 0) AS is_balanced
FROM
  raw_row_counts AS RRC
INNER JOIN
  staged_row_counts AS SRC
  ON SRC.source_table = RRC.source_table
  AND SRC.batch_id = RRC.batch_id
LEFT JOIN
  dq_row_counts AS DRC
  ON DRC.source_table = RRC.source_table
  AND DRC.batch_id = RRC.batch_id;
