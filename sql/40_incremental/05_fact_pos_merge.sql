-- fact_pos_transactions MERGE on pos_transaction_id. No POS delta exists today; this keeps a future POS delta file
-- from being ignored. POS has no updated_at, so a changed line (different hash in meta.fact_pos_load_state)
-- replaces the old one.
CREATE OR REPLACE TABLE stg.pos_merge_source AS
SELECT
  FPS.*,
  LST.pos_transaction_id IS NULL AS is_new,
  FPS.row_hash IS DISTINCT FROM LST.row_hash AS is_changed
FROM
  stg.fact_pos_source AS FPS
LEFT JOIN
  meta.fact_pos_load_state AS LST
  ON LST.pos_transaction_id = FPS.pos_transaction_id;

MERGE INTO mart.fact_pos_transactions AS FPT
USING stg.pos_merge_source AS SRC
ON FPT.pos_transaction_id = SRC.pos_transaction_id
WHEN MATCHED AND SRC.is_changed THEN UPDATE SET
  customer_sk = SRC.customer_sk,
  hotel_sk = SRC.hotel_sk,
  transaction_date_key = SRC.transaction_date_key,
  product_sk = SRC.product_sk,
  outlet_name = SRC.outlet_name,
  payment_method = SRC.payment_method,
  quantity = SRC.quantity,
  unit_price_amount = SRC.unit_price_amount,
  total_amount_idr = SRC.total_amount_idr,
  is_after_extract = SRC.is_after_extract,
  is_unit_price_imputed = SRC.is_unit_price_imputed,
  updated_at = CURRENT_LOCALTIMESTAMP()
WHEN NOT MATCHED THEN INSERT (
  pos_transaction_id, customer_sk, hotel_sk, transaction_date_key, product_sk, outlet_name, payment_method,
  quantity, unit_price_amount, total_amount_idr, is_after_extract, is_unit_price_imputed, created_at, updated_at
) VALUES (
  SRC.pos_transaction_id, SRC.customer_sk, SRC.hotel_sk, SRC.transaction_date_key, SRC.product_sk, SRC.outlet_name,
  SRC.payment_method, SRC.quantity, SRC.unit_price_amount, SRC.total_amount_idr, SRC.is_after_extract,
  SRC.is_unit_price_imputed, CURRENT_LOCALTIMESTAMP(), CURRENT_LOCALTIMESTAMP()
);

INSERT OR REPLACE INTO meta.fact_pos_load_state (
  pos_transaction_id,
  row_hash,
  batch_id
)
SELECT
  PMS.pos_transaction_id,
  PMS.row_hash,
  PMS.batch_id
FROM
  stg.pos_merge_source AS PMS
WHERE
  PMS.is_new
  OR PMS.is_changed;
