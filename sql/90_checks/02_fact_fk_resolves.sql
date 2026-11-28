-- Every fact foreign key points at an existing dimension row.
SELECT 'fact_bookings.customer_sk' AS foreign_key, FBK.booking_id AS business_key
FROM mart.fact_bookings AS FBK
WHERE NOT EXISTS (SELECT 1 FROM mart.dim_customer AS DCU WHERE DCU.customer_sk = FBK.customer_sk)
UNION ALL
SELECT 'fact_bookings.hotel_sk', FBK.booking_id
FROM mart.fact_bookings AS FBK
WHERE NOT EXISTS (SELECT 1 FROM mart.dim_hotel AS DHO WHERE DHO.hotel_sk = FBK.hotel_sk)
UNION ALL
SELECT 'fact_bookings.date_keys', FBK.booking_id
FROM mart.fact_bookings AS FBK
WHERE NOT EXISTS (SELECT 1 FROM mart.dim_date AS DDT WHERE DDT.date_key = FBK.check_in_date_key)
  OR NOT EXISTS (SELECT 1 FROM mart.dim_date AS DDT WHERE DDT.date_key = FBK.check_out_date_key)
  OR NOT EXISTS (SELECT 1 FROM mart.dim_date AS DDT WHERE DDT.date_key = FBK.created_date_key)
UNION ALL
SELECT 'fact_pos_transactions.customer_sk', FPT.pos_transaction_id
FROM mart.fact_pos_transactions AS FPT
WHERE NOT EXISTS (SELECT 1 FROM mart.dim_customer AS DCU WHERE DCU.customer_sk = FPT.customer_sk)
UNION ALL
SELECT 'fact_pos_transactions.other_keys', FPT.pos_transaction_id
FROM mart.fact_pos_transactions AS FPT
WHERE NOT EXISTS (SELECT 1 FROM mart.dim_hotel AS DHO WHERE DHO.hotel_sk = FPT.hotel_sk)
  OR NOT EXISTS (SELECT 1 FROM mart.dim_product AS DPR WHERE DPR.product_sk = FPT.product_sk)
  OR NOT EXISTS (SELECT 1 FROM mart.dim_date AS DDT WHERE DDT.date_key = FPT.transaction_date_key);
