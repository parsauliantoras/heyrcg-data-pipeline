-- fact_pos_transactions MERGE on pos_transaction_id. No POS delta exists today; this keeps a future POS
-- delta file from being ignored. POS has no updated_at, so a changed line (different hash) replaces the old one.
MERGE INTO mart.fact_pos_transactions AS FPT
USING stg.fact_pos_source AS FPS
ON FPT.pos_transaction_id = FPS.pos_transaction_id
WHEN MATCHED AND FPS.row_hash IS DISTINCT FROM FPT.row_hash THEN UPDATE SET
  customer_sk = FPS.customer_sk,
  hotel_sk = FPS.hotel_sk,
  transaction_date_key = FPS.transaction_date_key,
  product_sk = FPS.product_sk,
  outlet_name = FPS.outlet_name,
  payment_method = FPS.payment_method,
  quantity = FPS.quantity,
  unit_price_amount = FPS.unit_price_amount,
  total_amount_idr = FPS.total_amount_idr,
  is_after_extract = FPS.is_after_extract,
  is_unit_price_imputed = FPS.is_unit_price_imputed,
  row_hash = FPS.row_hash,
  batch_id = FPS.batch_id,
  updated_at = current_localtimestamp()
WHEN NOT MATCHED THEN INSERT (
  pos_transaction_id, customer_sk, hotel_sk, transaction_date_key, product_sk, outlet_name, payment_method,
  quantity, unit_price_amount, total_amount_idr, is_after_extract, is_unit_price_imputed, row_hash, batch_id,
  created_at, updated_at
) VALUES (
  FPS.pos_transaction_id, FPS.customer_sk, FPS.hotel_sk, FPS.transaction_date_key, FPS.product_sk, FPS.outlet_name,
  FPS.payment_method, FPS.quantity, FPS.unit_price_amount, FPS.total_amount_idr, FPS.is_after_extract,
  FPS.is_unit_price_imputed, FPS.row_hash, FPS.batch_id, current_localtimestamp(), current_localtimestamp()
);
