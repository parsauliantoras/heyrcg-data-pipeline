-- fact_pos_transactions initial build, physically ordered by transaction date. Business columns only;
-- pipeline-control columns go to meta.fact_pos_load_state.

CREATE OR REPLACE TABLE mart.fact_pos_transactions AS
SELECT
  FPS.pos_transaction_id,
  FPS.customer_sk,
  FPS.hotel_sk,
  FPS.transaction_date_key,
  FPS.product_sk,
  FPS.outlet_name,
  FPS.payment_method,
  FPS.quantity,
  FPS.unit_price_amount,
  FPS.total_amount_idr,
  FPS.is_after_extract,
  FPS.is_unit_price_imputed,
  CURRENT_LOCALTIMESTAMP() AS created_at,
  CURRENT_LOCALTIMESTAMP() AS updated_at
FROM
  stg.fact_pos_source AS FPS
ORDER BY
  FPS.transaction_date_key;

ALTER TABLE mart.fact_pos_transactions ADD PRIMARY KEY (pos_transaction_id);

INSERT OR REPLACE INTO meta.fact_pos_load_state (
  pos_transaction_id,
  row_hash,
  batch_id
)
SELECT
  FPS.pos_transaction_id,
  FPS.row_hash,
  FPS.batch_id
FROM
  stg.fact_pos_source AS FPS;
