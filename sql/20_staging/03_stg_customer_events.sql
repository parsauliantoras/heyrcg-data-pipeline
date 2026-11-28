-- Tier events of the batch for the SCD2 step: every distinct (customer_id, event time, tier).
-- Exact duplicates collapse here; chained changes are kept. Same time with different tiers is quarantined.

CREATE OR REPLACE TABLE stg.customer_events AS
WITH customer_events_distinct AS (
  SELECT
    CTY.customer_id,
    CTY.source_updated_at AS event_at,
    CTY.loyalty_tier,
    max(CTY.source_row_no) AS source_row_no
  FROM
    stg.customers_typed AS CTY
  WHERE
    NOT CTY.is_rejected
  GROUP BY
    CTY.customer_id,
    CTY.source_updated_at,
    CTY.loyalty_tier
),

customer_events_with_conflict AS (
  SELECT
    CED.*,
    COUNT(*) OVER (PARTITION BY CED.customer_id, CED.event_at) > 1 AS is_tier_conflict
  FROM
    customer_events_distinct AS CED
)

SELECT
  -- Customer Identifiers
  CEC.customer_id,

  -- Temporal
  CEC.event_at,

  -- Descriptive Attributes
  CEC.loyalty_tier,

  -- Lineage
  getvariable('batch_id') AS batch_id,
  CEC.source_row_no
FROM
  customer_events_with_conflict AS CEC
WHERE
  NOT CEC.is_tier_conflict;

INSERT INTO meta.dq_issue (batch_id, source_table, source_row_no, business_key, rule_code, action, detail)
SELECT
  getvariable('batch_id'),
  'customers',
  CED.source_row_no,
  CED.customer_id,
  'tier_conflict_same_timestamp',
  'rejected',
  'different tiers with the same updated_at ' || CAST(CED.event_at AS VARCHAR) || '; no tier change applied'
FROM
  (
    SELECT
      CTY.customer_id,
      CTY.source_updated_at AS event_at,
      CTY.source_row_no,
      COUNT(DISTINCT CTY.loyalty_tier) OVER (PARTITION BY CTY.customer_id, CTY.source_updated_at) AS num_tiers
    FROM
      stg.customers_typed AS CTY
    WHERE
      NOT CTY.is_rejected
  ) AS CED
WHERE
  CED.num_tiers > 1;
