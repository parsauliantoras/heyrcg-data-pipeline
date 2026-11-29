-- Exactly one current version per customer, and is_current agrees with an open valid_to.
SELECT
  DCU.customer_id,
  COUNT(*) FILTER (WHERE DCU.is_current) AS num_current,
  COUNT(*) FILTER (WHERE DCU.is_current <> (DCU.valid_to = CAST(GETVARIABLE('open_valid_to') AS TIMESTAMP))) AS num_mismatched
FROM
  mart.dim_customer AS DCU
GROUP BY
  DCU.customer_id
HAVING
  COUNT(*) FILTER (WHERE DCU.is_current) <> 1
  OR COUNT(*) FILTER (WHERE DCU.is_current <> (DCU.valid_to = CAST(GETVARIABLE('open_valid_to') AS TIMESTAMP))) > 0;
