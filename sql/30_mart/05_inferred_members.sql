-- Inferred members: a customer_id used by a booking or POS line but absent from dim_customer gets a
-- placeholder version (is_inferred, Unknown attributes) so the fact keeps its business key.
-- When the real customer arrives, the SCD2 step overwrites this row in place (docs/specs §6).
-- Runs in the initial build and in every incremental batch, after the customer SCD2 step.
-- A booking is flagged while its customer has no real (non-inferred) row, so a rerun logs the same issue.

INSERT INTO meta.dq_issue (batch_id, source_table, source_row_no, business_key, rule_code, action, detail)
SELECT
  GETVARIABLE('batch_id'),
  'bookings',
  STB.source_row_no,
  STB.booking_id,
  'orphan_customer_id',
  'flagged',
  'customer_id ' || STB.customer_id || ' not found in any customer file; linked to an inferred member'
FROM
  stg.bookings AS STB
WHERE
  STB.customer_id IS NOT NULL
  AND NOT EXISTS (
    SELECT
      1
    FROM
      mart.dim_customer AS DCU
    WHERE
      DCU.customer_id = STB.customer_id
      AND NOT DCU.is_inferred
  );

INSERT INTO mart.dim_customer (
  customer_id, loyalty_tier, full_name, email, is_email_valid, phone, city, nationality,
  valid_from, valid_to, is_current, version_no, is_inferred, source_updated_at, batch_id
)
WITH orphan_customer_ids AS (
  SELECT
    STB.customer_id
  FROM
    stg.bookings AS STB
  WHERE
    STB.customer_id IS NOT NULL
  UNION
  SELECT
    STP.customer_id
  FROM
    stg.pos_transactions AS STP
  WHERE
    STP.customer_id IS NOT NULL
)

SELECT
  OCI.customer_id,
  'Unknown' AS loyalty_tier,
  'Unknown' AS full_name,
  'Unknown' AS email,
  FALSE AS is_email_valid,
  'Unknown' AS phone,
  'Unknown' AS city,
  'Unknown' AS nationality,
  CAST(GETVARIABLE('first_valid_from') AS TIMESTAMP) AS valid_from,
  CAST(GETVARIABLE('open_valid_to') AS TIMESTAMP) AS valid_to,
  TRUE AS is_current,
  1 AS version_no,
  TRUE AS is_inferred,
  CAST(GETVARIABLE('first_valid_from') AS TIMESTAMP) AS source_updated_at,
  GETVARIABLE('batch_id') AS batch_id
FROM
  orphan_customer_ids AS OCI
WHERE
  NOT EXISTS (
    SELECT
      1
    FROM
      mart.dim_customer AS DCU
    WHERE
      DCU.customer_id = OCI.customer_id
  )
ORDER BY
  OCI.customer_id;
