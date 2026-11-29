-- Tier events of the batch for the SCD2 step: every distinct (customer_id, event time, tier).
-- Exact duplicates collapse here; chained changes are kept. Same time with different tiers is quarantined.

-- Customer and time pairs that carry more than one tier: no tier change is applied for them.
CREATE OR REPLACE TABLE stg.customer_event_conflicts AS
SELECT
  CTY.customer_id,
  CTY.source_updated_at AS event_at
FROM
  stg.customers_typed AS CTY
WHERE
  NOT CTY.is_rejected
GROUP BY
  CTY.customer_id,
  CTY.source_updated_at
HAVING
  COUNT(DISTINCT CTY.loyalty_tier) > 1;

CREATE OR REPLACE TABLE stg.customer_events AS
SELECT
  -- Customer Identifiers
  CTY.customer_id,

  -- Temporal
  CTY.source_updated_at AS event_at,

  -- Descriptive Attributes
  CTY.loyalty_tier,

  -- Lineage
  GETVARIABLE('batch_id') AS batch_id,
  MAX(CTY.source_row_no) AS source_row_no
FROM
  stg.customers_typed AS CTY
LEFT JOIN
  stg.customer_event_conflicts AS CEC
  ON CEC.customer_id = CTY.customer_id
  AND CEC.event_at = CTY.source_updated_at
WHERE
  NOT CTY.is_rejected
  AND CEC.customer_id IS NULL
GROUP BY
  CTY.customer_id,
  CTY.source_updated_at,
  CTY.loyalty_tier;

INSERT INTO meta.dq_issue (batch_id, source_table, source_row_no, business_key, rule_code, action, detail)
SELECT
  GETVARIABLE('batch_id'),
  'customers',
  CTY.source_row_no,
  CTY.customer_id,
  'tier_conflict_same_timestamp',
  'skipped',
  'different tiers with the same updated_at ' || CAST(CTY.source_updated_at AS VARCHAR) || '; no tier change applied'
FROM
  stg.customers_typed AS CTY
INNER JOIN
  stg.customer_event_conflicts AS CEC
  ON CEC.customer_id = CTY.customer_id
  AND CEC.event_at = CTY.source_updated_at
WHERE
  NOT CTY.is_rejected;
