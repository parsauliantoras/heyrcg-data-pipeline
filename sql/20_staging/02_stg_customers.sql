-- Stage the current batch of customers: typed and cleaned. stg.customers = one SCD1 survivor per customer_id.
-- Survivor order: latest updated_at, valid email, most filled fields, last row in file (docs/specs §5).

CREATE OR REPLACE TABLE stg.customers_typed AS
WITH customers_batch_raw AS (
  SELECT
    RCU.source_row_no,
    NULLIF(TRIM(RCU.customer_id), '') AS customer_id,
    NULLIF(TRIM(RCU.full_name), '') AS full_name,
    NULLIF(LOWER(TRIM(RCU.email)), '') AS email,
    COALESCE(REGEXP_FULL_MATCH(LOWER(TRIM(RCU.email)), '[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}'), FALSE) AS is_email_valid,
    NULLIF(TRIM(RCU.phone), '') AS phone,
    NULLIF(TRIM(RCU.city), '') AS city,
    NULLIF(TRIM(RCU.nationality), '') AS nationality,
    TRY_CAST(RCU.joined_date AS DATE) AS joined_date,
    NULLIF(LOWER(TRIM(RCU.loyalty_tier)), '') AS source_loyalty_tier,
    COALESCE(TRY_CAST(RCU.updated_at AS TIMESTAMP), CAST(GETVARIABLE('initial_watermark_at') AS TIMESTAMP)) AS source_updated_at
  FROM
    raw.customers AS RCU
  WHERE
    RCU.batch_id = GETVARIABLE('batch_id')
)

SELECT
  -- Customer Identifiers
  CBR.customer_id,
  CBR.source_row_no,

  -- Temporal
  CBR.joined_date,
  CBR.source_updated_at,

  -- Descriptive Attributes
  CBR.full_name,
  CBR.email,
  CBR.is_email_valid,
  CBR.phone,
  CBR.city,
  CBR.nationality,
  CBR.source_loyalty_tier,
  COALESCE(STM.loyalty_tier, 'Unknown') AS loyalty_tier,

  -- Flags
  CBR.source_loyalty_tier IS NOT NULL AND STM.loyalty_tier IS NULL AS is_tier_unmapped,
  CBR.customer_id IS NULL AS is_rejected,
  ROW_NUMBER() OVER (
    PARTITION BY CBR.customer_id
    ORDER BY
      CBR.source_updated_at DESC NULLS LAST,
      CBR.is_email_valid DESC,
      CAST(CBR.full_name IS NOT NULL AS INTEGER) + CAST(CBR.email IS NOT NULL AS INTEGER) + CAST(CBR.phone IS NOT NULL AS INTEGER)
        + CAST(CBR.city IS NOT NULL AS INTEGER) + CAST(CBR.nationality IS NOT NULL AS INTEGER) + CAST(CBR.joined_date IS NOT NULL AS INTEGER)
        + CAST(CBR.source_loyalty_tier IS NOT NULL AS INTEGER) DESC,
      CBR.source_row_no DESC
  ) AS survivor_rank
FROM
  customers_batch_raw AS CBR
LEFT JOIN
  stg.seed_tier_map AS STM
  ON STM.source_value = CBR.source_loyalty_tier;

CREATE OR REPLACE TABLE stg.customers AS
SELECT
  -- Customer Identifiers
  CTY.customer_id,

  -- Temporal
  CTY.joined_date,
  CTY.source_updated_at,

  -- Descriptive Attributes (null strategy: missing text is 'Unknown', docs/specs §6)
  COALESCE(CTY.full_name, 'Unknown') AS full_name,
  COALESCE(CTY.email, 'Unknown') AS email,
  CTY.is_email_valid,
  COALESCE(CTY.phone, 'Unknown') AS phone,
  COALESCE(CTY.city, 'Unknown') AS city,
  COALESCE(CTY.nationality, 'Unknown') AS nationality,
  CTY.loyalty_tier,

  -- Lineage
  GETVARIABLE('batch_id') AS batch_id,
  CTY.source_row_no
FROM
  stg.customers_typed AS CTY
WHERE
  CTY.survivor_rank = 1
  AND NOT CTY.is_rejected;

INSERT INTO meta.dq_issue (batch_id, source_table, source_row_no, business_key, rule_code, action, detail)
SELECT
  GETVARIABLE('batch_id'),
  'customers',
  CTY.source_row_no,
  CTY.customer_id,
  'missing_business_key',
  'rejected',
  'customer_id missing'
FROM
  stg.customers_typed AS CTY
WHERE
  CTY.is_rejected
UNION ALL
SELECT
  GETVARIABLE('batch_id'),
  'customers',
  CTY.source_row_no,
  CTY.customer_id,
  'customer_deduplicated',
  'deduplicated',
  'another row for this customer_id in the batch was kept for SCD1 attributes'
FROM
  stg.customers_typed AS CTY
WHERE
  CTY.survivor_rank > 1
  AND NOT CTY.is_rejected
UNION ALL
SELECT
  GETVARIABLE('batch_id'),
  'customers',
  STC.source_row_no,
  STC.customer_id,
  'invalid_email',
  'flagged',
  'email fails the format check: ' || COALESCE(STC.email, 'NULL')
FROM
  stg.customers AS STC
WHERE
  NOT STC.is_email_valid
UNION ALL
SELECT
  GETVARIABLE('batch_id'),
  'customers',
  CTY.source_row_no,
  CTY.customer_id,
  'unmapped_tier',
  'flagged',
  'tier value not in seeds/tier_map.csv, stored as Unknown: ' || CTY.source_loyalty_tier
FROM
  stg.customers_typed AS CTY
WHERE
  CTY.is_tier_unmapped
  AND CTY.survivor_rank = 1;
