-- Every fact foreign key points at an existing dimension row.
SELECT
  'fact_bookings.customer_sk' AS foreign_key,
  FBK.booking_id AS business_key
FROM
  mart.fact_bookings AS FBK
LEFT JOIN
  mart.dim_customer AS DCU
  ON DCU.customer_sk = FBK.customer_sk
WHERE
  DCU.customer_sk IS NULL
UNION ALL
SELECT
  'fact_bookings.hotel_sk',
  FBK.booking_id
FROM
  mart.fact_bookings AS FBK
LEFT JOIN
  mart.dim_hotel AS DHO
  ON DHO.hotel_sk = FBK.hotel_sk
WHERE
  DHO.hotel_sk IS NULL
UNION ALL
SELECT
  'fact_bookings.date_keys',
  FBK.booking_id
FROM
  mart.fact_bookings AS FBK
LEFT JOIN
  mart.dim_date AS DCI
  ON DCI.date_key = FBK.check_in_date_key
LEFT JOIN
  mart.dim_date AS DCO
  ON DCO.date_key = FBK.check_out_date_key
LEFT JOIN
  mart.dim_date AS DCR
  ON DCR.date_key = FBK.created_date_key
WHERE
  DCI.date_key IS NULL
  OR DCO.date_key IS NULL
  OR DCR.date_key IS NULL
UNION ALL
SELECT
  'fact_pos_transactions.customer_sk',
  FPT.pos_transaction_id
FROM
  mart.fact_pos_transactions AS FPT
LEFT JOIN
  mart.dim_customer AS DCU
  ON DCU.customer_sk = FPT.customer_sk
WHERE
  DCU.customer_sk IS NULL
UNION ALL
SELECT
  'fact_pos_transactions.other_keys',
  FPT.pos_transaction_id
FROM
  mart.fact_pos_transactions AS FPT
LEFT JOIN
  mart.dim_hotel AS DHO
  ON DHO.hotel_sk = FPT.hotel_sk
LEFT JOIN
  mart.dim_product AS DPR
  ON DPR.product_sk = FPT.product_sk
LEFT JOIN
  mart.dim_date AS DDT
  ON DDT.date_key = FPT.transaction_date_key
WHERE
  DHO.hotel_sk IS NULL
  OR DPR.product_sk IS NULL
  OR DDT.date_key IS NULL;
