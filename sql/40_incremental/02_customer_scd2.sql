-- Customer SCD2 on loyalty_tier with one split rule for normal and late events (docs/specs §7.4).
-- For each tier event at time t, find the version V that covers t:
--   same tier as the previous tier -> no-op; otherwise V ends at t and a new version starts at t.
--   If the last new version would have the same tier as the next version W, W is extended back instead.
-- No version is ever deleted. Facts inside each new window are re-keyed in 06_fact_rekey.sql.

-- Events of the batch, numbered per customer, with the customer's state in the dimension.
CREATE OR REPLACE TABLE stg.scd2_events AS
SELECT
  -- Customer Identifiers
  CEV.customer_id,
  CEV.source_row_no,

  -- Temporal
  CEV.event_at,

  -- Descriptive Attributes
  CEV.loyalty_tier,
  CASE
    WHEN NOT EXISTS (SELECT 1 FROM mart.dim_customer AS DCU WHERE DCU.customer_id = CEV.customer_id) THEN 'new'
    WHEN NOT EXISTS (
      SELECT 1 FROM mart.dim_customer AS DCU WHERE DCU.customer_id = CEV.customer_id AND NOT DCU.is_inferred
    ) THEN 'inferred'
    ELSE 'existing'
  END AS customer_state,
  ROW_NUMBER() OVER (
    PARTITION BY CEV.customer_id
    ORDER BY CEV.event_at, CEV.source_row_no
  ) AS event_seq
FROM
  stg.customer_events AS CEV;

-- Inferred member: the real record fills the placeholder in place, every attribute included
-- (first event's tier; SCD1 attributes from the batch's latest row). No new version.
UPDATE mart.dim_customer AS DCU
SET
  loyalty_tier = SEV.loyalty_tier,
  full_name = STC.full_name,
  email = STC.email,
  is_email_valid = STC.is_email_valid,
  phone = STC.phone,
  city = STC.city,
  nationality = STC.nationality,
  joined_date = STC.joined_date,
  is_inferred = FALSE,
  updated_at = CURRENT_LOCALTIMESTAMP()
FROM
  stg.scd2_events AS SEV
INNER JOIN
  stg.customers AS STC
  ON STC.customer_id = SEV.customer_id
WHERE
  SEV.customer_state = 'inferred'
  AND SEV.event_seq = 1
  AND DCU.customer_id = SEV.customer_id;

-- New customer: version 1 from first_valid_from with the first event's tier.
INSERT INTO mart.dim_customer (
  customer_id, loyalty_tier, full_name, email, is_email_valid, phone, city, nationality, joined_date,
  valid_from, valid_to, is_current, version_no, is_inferred
)
SELECT
  SEV.customer_id,
  SEV.loyalty_tier,
  STC.full_name,
  STC.email,
  STC.is_email_valid,
  STC.phone,
  STC.city,
  STC.nationality,
  STC.joined_date,
  CAST(GETVARIABLE('first_valid_from') AS TIMESTAMP) AS valid_from,
  CAST(GETVARIABLE('open_valid_to') AS TIMESTAMP) AS valid_to,
  TRUE AS is_current,
  1 AS version_no,
  FALSE AS is_inferred
FROM
  stg.scd2_events AS SEV
LEFT JOIN
  stg.customers AS STC
  ON STC.customer_id = SEV.customer_id
WHERE
  SEV.customer_state = 'new'
  AND SEV.event_seq = 1
ORDER BY
  SEV.customer_id;

-- Remaining events, each with its covering version; an event is kept when its tier differs from the
-- previous tier in that version (starting from the version's own tier). Dropped events are no-ops.
CREATE OR REPLACE TABLE stg.scd2_split_events AS
WITH remaining_events AS (
  SELECT
    SEV.*
  FROM
    stg.scd2_events AS SEV
  WHERE
    NOT (SEV.customer_state IN ('new', 'inferred') AND SEV.event_seq = 1)
),

events_with_covering_version AS (
  SELECT
    REV.*,
    DCU.customer_sk AS covering_customer_sk,
    DCU.loyalty_tier AS covering_tier,
    DCU.valid_to AS covering_valid_to,
    DCU.is_current AS is_covering_current
  FROM
    remaining_events AS REV
  INNER JOIN
    mart.dim_customer AS DCU
    ON DCU.customer_id = REV.customer_id
    AND DCU.valid_from <= REV.event_at
    AND REV.event_at < DCU.valid_to
),

events_with_previous_tier AS (
  SELECT
    ECV.*,
    COALESCE(
      LAG(ECV.loyalty_tier) OVER (
        PARTITION BY ECV.covering_customer_sk
        ORDER BY ECV.event_at, ECV.source_row_no
      ),
      ECV.covering_tier
    ) AS previous_tier
  FROM
    events_with_covering_version AS ECV
)

SELECT
  EPT.customer_id,
  EPT.source_row_no,
  EPT.event_at,
  EPT.loyalty_tier,
  EPT.customer_state,
  EPT.event_seq,
  EPT.covering_customer_sk,
  EPT.covering_tier,
  EPT.covering_valid_to,
  EPT.is_covering_current,
  EPT.previous_tier,
  EPT.loyalty_tier <> EPT.previous_tier AS is_kept
FROM
  events_with_previous_tier AS EPT;

-- One planned change per kept event: a new version, or an extension of the next version W.
CREATE OR REPLACE TABLE stg.scd2_planned_versions AS
WITH kept_events_with_next_event AS (
  SELECT
    SSE.*,
    LEAD(SSE.event_at) OVER (
      PARTITION BY SSE.covering_customer_sk
      ORDER BY SSE.event_at, SSE.source_row_no
    ) AS next_event_at
  FROM
    stg.scd2_split_events AS SSE
  WHERE
    SSE.is_kept
),

kept_events_with_bounds AS (
  SELECT
    KNE.*,
    COALESCE(KNE.next_event_at, KNE.covering_valid_to) AS new_valid_to,
    KNE.next_event_at IS NULL AS is_last_in_version
  FROM
    kept_events_with_next_event AS KNE
),

kept_events_with_next AS (
  SELECT
    KEB.*,
    NXT.customer_sk AS next_customer_sk,
    COALESCE(KEB.is_last_in_version AND NXT.loyalty_tier = KEB.loyalty_tier, FALSE) AS is_extending_next
  FROM
    kept_events_with_bounds AS KEB
  LEFT JOIN
    mart.dim_customer AS NXT
    ON NXT.customer_id = KEB.customer_id
    AND NXT.valid_from = KEB.covering_valid_to
)

SELECT
  KEN.customer_id,
  KEN.source_row_no,
  KEN.event_at,
  KEN.loyalty_tier,
  KEN.customer_state,
  KEN.event_seq,
  KEN.covering_customer_sk,
  KEN.covering_tier,
  KEN.covering_valid_to,
  KEN.is_covering_current,
  KEN.new_valid_to,
  KEN.is_last_in_version,
  KEN.next_customer_sk,
  KEN.is_extending_next,
  CASE
    WHEN KEN.is_extending_next THEN KEN.next_customer_sk
    ELSE NEXTVAL('mart.seq_customer_sk')
  END AS new_customer_sk
FROM
  kept_events_with_next AS KEN;

-- Re-key windows for 06_fact_rekey.sql: facts of the customer in [window_from, window_to) move from the
-- covering version to the new (or extended) version.
CREATE OR REPLACE TABLE stg.customer_rekey_window AS
SELECT
  SPV.customer_id,
  SPV.covering_customer_sk AS old_customer_sk,
  SPV.new_customer_sk,
  SPV.event_at AS window_from,
  SPV.new_valid_to AS window_to
FROM
  stg.scd2_planned_versions AS SPV;

-- Close each covering version at its first kept event.
UPDATE mart.dim_customer AS DCU
SET
  valid_to = FKE.first_event_at,
  is_current = FALSE,
  updated_at = CURRENT_LOCALTIMESTAMP()
FROM
  (
    SELECT
      SPV.covering_customer_sk,
      MIN(SPV.event_at) AS first_event_at
    FROM
      stg.scd2_planned_versions AS SPV
    GROUP BY
      SPV.covering_customer_sk
  ) AS FKE
WHERE
  DCU.customer_sk = FKE.covering_customer_sk;

-- Extend the next version backward when the late event carries its tier.
UPDATE mart.dim_customer AS DCU
SET
  valid_from = SPV.event_at,
  updated_at = CURRENT_LOCALTIMESTAMP()
FROM
  stg.scd2_planned_versions AS SPV
WHERE
  SPV.is_extending_next
  AND DCU.customer_sk = SPV.next_customer_sk;

-- Insert the new versions, copying SCD1 attributes from the covering version.
INSERT INTO mart.dim_customer (
  customer_sk, customer_id, loyalty_tier, full_name, email, is_email_valid, phone, city, nationality, joined_date,
  valid_from, valid_to, is_current, version_no, is_inferred
)
SELECT
  SPV.new_customer_sk,
  SPV.customer_id,
  SPV.loyalty_tier,
  COV.full_name,
  COV.email,
  COV.is_email_valid,
  COV.phone,
  COV.city,
  COV.nationality,
  COV.joined_date,
  SPV.event_at AS valid_from,
  SPV.new_valid_to AS valid_to,
  SPV.new_valid_to = CAST(GETVARIABLE('open_valid_to') AS TIMESTAMP) AS is_current,
  0 AS version_no,
  FALSE AS is_inferred
FROM
  stg.scd2_planned_versions AS SPV
INNER JOIN
  mart.dim_customer AS COV
  ON COV.customer_sk = SPV.covering_customer_sk
WHERE
  NOT SPV.is_extending_next;

-- New and inferred customers got their attributes from this batch above: record their SCD1 source time.
INSERT OR REPLACE INTO meta.customer_load_state (
  customer_id,
  scd1_source_updated_at,
  batch_id
)
SELECT
  STC.customer_id,
  STC.source_updated_at,
  STC.batch_id
FROM
  stg.customers AS STC
INNER JOIN
  stg.scd2_events AS SEV
  ON SEV.customer_id = STC.customer_id
  AND SEV.event_seq = 1
WHERE
  SEV.customer_state IN ('new', 'inferred');

-- SCD1: when the batch's latest row for a customer is newer than the stored attributes' source time
-- (meta.customer_load_state), write its attributes to every version; a late file never writes older values.
CREATE OR REPLACE TABLE stg.scd1_changes AS
SELECT
  STC.customer_id,
  STC.source_updated_at,
  STC.full_name IS DISTINCT FROM CUR.full_name
    OR STC.email IS DISTINCT FROM CUR.email
    OR STC.phone IS DISTINCT FROM CUR.phone
    OR STC.city IS DISTINCT FROM CUR.city
    OR STC.nationality IS DISTINCT FROM CUR.nationality
    OR STC.joined_date IS DISTINCT FROM CUR.joined_date AS is_attribute_changed
FROM
  stg.customers AS STC
INNER JOIN
  mart.dim_customer AS CUR
  ON CUR.customer_id = STC.customer_id
  AND CUR.is_current
LEFT JOIN
  meta.customer_load_state AS CLS
  ON CLS.customer_id = STC.customer_id
WHERE
  STC.source_updated_at > COALESCE(CLS.scd1_source_updated_at, CAST(GETVARIABLE('first_valid_from') AS TIMESTAMP));

UPDATE mart.dim_customer AS DCU
SET
  full_name = STC.full_name,
  email = STC.email,
  is_email_valid = STC.is_email_valid,
  phone = STC.phone,
  city = STC.city,
  nationality = STC.nationality,
  joined_date = STC.joined_date,
  updated_at = CURRENT_LOCALTIMESTAMP()
FROM
  stg.customers AS STC
INNER JOIN
  stg.scd1_changes AS SCC
  ON SCC.customer_id = STC.customer_id
WHERE
  DCU.customer_id = STC.customer_id
  AND SCC.is_attribute_changed;

INSERT OR REPLACE INTO meta.customer_load_state (
  customer_id,
  scd1_source_updated_at,
  batch_id
)
SELECT
  SCC.customer_id,
  SCC.source_updated_at,
  GETVARIABLE('batch_id') AS batch_id
FROM
  stg.scd1_changes AS SCC;

-- Renumber versions and recompute is_current for customers touched by this batch.
UPDATE mart.dim_customer AS DCU
SET
  version_no = RNK.version_no,
  is_current = DCU.valid_to = CAST(GETVARIABLE('open_valid_to') AS TIMESTAMP)
FROM
  (
    SELECT
      DCX.customer_sk,
      ROW_NUMBER() OVER (PARTITION BY DCX.customer_id ORDER BY DCX.valid_from) AS version_no
    FROM
      mart.dim_customer AS DCX
    WHERE
      DCX.customer_id IN (SELECT SEV.customer_id FROM stg.scd2_events AS SEV)
  ) AS RNK
WHERE
  DCU.customer_sk = RNK.customer_sk
  AND (DCU.version_no <> RNK.version_no OR DCU.is_current <> (DCU.valid_to = CAST(GETVARIABLE('open_valid_to') AS TIMESTAMP)));

-- Events processed in this batch, for the customers watermark.
CREATE OR REPLACE TABLE stg.customer_applied_events AS
SELECT
  SEV.customer_id,
  SEV.event_at
FROM
  stg.scd2_events AS SEV;

CREATE OR REPLACE TABLE stg.scd2_counts AS
SELECT
  (SELECT COUNT(DISTINCT SPV.covering_customer_sk) FROM stg.scd2_planned_versions AS SPV) AS customers_versions_closed,
  (SELECT COUNT(*) FROM stg.scd2_planned_versions AS SPV WHERE NOT SPV.is_extending_next) AS customers_versions_inserted,
  (SELECT COUNT(*) FROM stg.scd2_events AS SEV WHERE SEV.customer_state = 'new' AND SEV.event_seq = 1) AS customers_new,
  (
    SELECT
      COUNT(*)
    FROM
      stg.scd1_changes AS SCC
    WHERE
      SCC.is_attribute_changed
      AND SCC.customer_id NOT IN (SELECT SPV.customer_id FROM stg.scd2_planned_versions AS SPV)
      AND SCC.customer_id NOT IN (SELECT SEV.customer_id FROM stg.scd2_events AS SEV WHERE SEV.customer_state = 'new')
  ) AS customers_scd1_updated,
  (
    SELECT
      COUNT(*)
    FROM
      stg.scd2_split_events AS SSE
    WHERE
      NOT SSE.is_kept
      AND SSE.customer_id NOT IN (SELECT SCC.customer_id FROM stg.scd1_changes AS SCC WHERE SCC.is_attribute_changed)
  ) AS customers_noop,
  (SELECT COUNT(*) FROM stg.scd2_planned_versions AS SPV WHERE NOT SPV.is_covering_current) AS late_events;
