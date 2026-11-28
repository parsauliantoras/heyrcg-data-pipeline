-- Re-key facts inside SCD2 split windows (docs/specs §7.4): a fact of the customer whose as-of date lies
-- in [window_from, window_to) moves from the covering version to the new version. The date-window
-- predicate keeps the update inside a few date-ordered blocks (docs/specs §8).

CREATE OR REPLACE TABLE stg.rekey_counts AS
SELECT
  (
    SELECT
      COUNT(*)
    FROM
      mart.fact_bookings AS FBK
    INNER JOIN
      stg.customer_rekey_window AS CRW
      ON FBK.customer_sk = CRW.old_customer_sk
      AND FBK.booking_as_of_at >= CRW.window_from
      AND FBK.booking_as_of_at < CRW.window_to
  )
  + (
    SELECT
      COUNT(*)
    FROM
      mart.fact_pos_transactions AS FPT
    INNER JOIN
      mart.dim_date AS DDT
      ON DDT.date_key = FPT.transaction_date_key
    INNER JOIN
      stg.customer_rekey_window AS CRW
      ON FPT.customer_sk = CRW.old_customer_sk
      AND CAST(DDT.calendar_date AS TIMESTAMP) >= CRW.window_from
      AND CAST(DDT.calendar_date AS TIMESTAMP) < CRW.window_to
  ) AS facts_rekeyed;

UPDATE mart.fact_bookings AS FBK
SET
  customer_sk = CRW.new_customer_sk,
  updated_at = current_localtimestamp()
FROM
  stg.customer_rekey_window AS CRW
WHERE
  FBK.customer_sk = CRW.old_customer_sk
  AND FBK.booking_as_of_at >= CRW.window_from
  AND FBK.booking_as_of_at < CRW.window_to;

UPDATE mart.fact_pos_transactions AS FPT
SET
  customer_sk = CRW.new_customer_sk,
  updated_at = current_localtimestamp()
FROM
  stg.customer_rekey_window AS CRW
INNER JOIN
  mart.dim_date AS DDT
  ON CAST(DDT.calendar_date AS TIMESTAMP) >= CRW.window_from
  AND CAST(DDT.calendar_date AS TIMESTAMP) < CRW.window_to
WHERE
  DDT.date_key = FPT.transaction_date_key
  AND FPT.customer_sk = CRW.old_customer_sk
  AND CAST(DDT.calendar_date AS TIMESTAMP) >= CRW.window_from
  AND CAST(DDT.calendar_date AS TIMESTAMP) < CRW.window_to;
