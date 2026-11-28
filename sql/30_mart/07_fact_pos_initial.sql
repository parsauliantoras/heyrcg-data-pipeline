-- fact_pos_transactions: one row per POS line item (pos_transaction_id), physically ordered by
-- transaction date. customer_sk = version valid on the transaction date, -1 when no customer.

CREATE OR REPLACE VIEW stg.fact_pos_source AS
SELECT
  -- Transaction Identifiers
  STP.pos_transaction_id,
  COALESCE(DCU.customer_sk, -1) AS customer_sk,
  COALESCE(DHO.hotel_sk, -1) AS hotel_sk,
  COALESCE(DDT.date_key, -1) AS transaction_date_key,
  COALESCE(DPR.product_sk, -1) AS product_sk,

  -- Descriptive Attributes
  STP.outlet_name,
  STP.payment_method,

  -- Measures
  STP.quantity,
  STP.unit_price_amount,
  STP.total_amount_idr,

  -- Flags
  STP.is_after_extract,
  STP.is_unit_price_imputed,

  -- Change Detection
  md5(concat_ws('|',
    COALESCE(STP.customer_id, 'null'), STP.hotel_id, STP.transaction_date, STP.product_id, STP.outlet_name,
    STP.payment_method, STP.quantity, STP.unit_price_amount, STP.total_amount_idr
  )) AS row_hash,

  -- Lineage
  STP.batch_id
FROM
  stg.pos_transactions AS STP
LEFT JOIN
  mart.dim_customer AS DCU
  ON DCU.customer_id = STP.customer_id
  AND DCU.valid_from <= CAST(STP.transaction_date AS TIMESTAMP)
  AND CAST(STP.transaction_date AS TIMESTAMP) < DCU.valid_to
LEFT JOIN
  mart.dim_hotel AS DHO
  ON DHO.hotel_id = STP.hotel_id
LEFT JOIN
  mart.dim_date AS DDT
  ON DDT.calendar_date = STP.transaction_date
LEFT JOIN
  mart.dim_product AS DPR
  ON DPR.product_id = STP.product_id;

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
