-- fact_pos_transactions initial build, physically ordered by transaction date.

CREATE OR REPLACE TABLE mart.fact_pos_transactions AS
SELECT
  FPS.*,
  current_localtimestamp() AS created_at,
  current_localtimestamp() AS updated_at
FROM
  stg.fact_pos_source AS FPS
ORDER BY
  FPS.transaction_date_key;

ALTER TABLE mart.fact_pos_transactions ADD PRIMARY KEY (pos_transaction_id);
