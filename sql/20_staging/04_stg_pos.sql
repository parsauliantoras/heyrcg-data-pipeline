-- Stage the current batch of POS line items: dates parsed per format, amounts cleaned, hotel and
-- product filled, deduplicated on pos_transaction_id. Rules and evidence: docs/specs §5.

CREATE OR REPLACE TABLE stg.pos_typed AS
WITH pos_batch_raw AS (
  SELECT
    RPT.source_row_no,
    NULLIF(TRIM(RPT.pos_transaction_id), '') AS pos_transaction_id,
    NULLIF(TRIM(RPT.customer_id), '') AS customer_id,
    NULLIF(TRIM(RPT.outlet_name), '') AS outlet_name,
    stg.make_hotel_name(RPT.hotel_name) AS source_hotel_name,
    TRIM(RPT.transaction_date) AS source_transaction_date,
    LOWER(TRIM(RPT.item_name)) AS source_item_name,
    NULLIF(TRIM(RPT.category), '') AS source_category,
    LOWER(TRIM(RPT.payment_method)) AS source_payment_method,
    TRY_CAST(RPT.quantity AS INTEGER) AS quantity,
    stg.parse_amount(RPT.unit_price) AS source_unit_price_amount,
    stg.parse_amount(RPT.total_amount) AS total_amount_idr,
    HASH(
      RPT.pos_transaction_id, RPT.outlet_name, RPT.hotel_name, RPT.transaction_date, RPT.customer_id,
      RPT.item_name, RPT.category, RPT.quantity, RPT.unit_price, RPT.total_amount, RPT.payment_method, RPT.staff_id
    ) AS row_content_hash
  FROM
    raw.pos_transactions AS RPT
  WHERE
    RPT.batch_id = GETVARIABLE('batch_id')
),

pos_with_dates AS (
  -- Each format is matched by pattern before parsing: '-' is month-first and '/' is day-first,
  -- proven on the unambiguous rows (docs/specs §5).
  SELECT
    PBR.*,
    CASE
      WHEN REGEXP_FULL_MATCH(PBR.source_transaction_date, '\d{4}-\d{2}-\d{2}')
        THEN TRY_CAST(TRY_STRPTIME(PBR.source_transaction_date, '%Y-%m-%d') AS DATE)
      WHEN REGEXP_FULL_MATCH(PBR.source_transaction_date, '\d{8}')
        THEN TRY_CAST(TRY_STRPTIME(PBR.source_transaction_date, '%Y%m%d') AS DATE)
      WHEN REGEXP_FULL_MATCH(PBR.source_transaction_date, '\d{1,2} [A-Za-z]{3} \d{4}')
        THEN TRY_CAST(TRY_STRPTIME(PBR.source_transaction_date, '%d %b %Y') AS DATE)
      WHEN REGEXP_FULL_MATCH(PBR.source_transaction_date, '\d{2}-\d{2}-\d{4}')
        THEN TRY_CAST(TRY_STRPTIME(PBR.source_transaction_date, '%m-%d-%Y') AS DATE)
      WHEN REGEXP_FULL_MATCH(PBR.source_transaction_date, '\d{2}/\d{2}/\d{4}')
        THEN TRY_CAST(TRY_STRPTIME(PBR.source_transaction_date, '%d/%m/%Y') AS DATE)
    END AS transaction_date
  FROM
    pos_batch_raw AS PBR
),

outlet_hotel_map AS (
  SELECT
    PWD.outlet_name,
    MIN(PWD.source_hotel_name) AS hotel_name,
    COUNT(DISTINCT PWD.source_hotel_name) AS num_hotels
  FROM
    pos_with_dates AS PWD
  WHERE
    PWD.source_hotel_name IS NOT NULL
    AND PWD.outlet_name IS NOT NULL
  GROUP BY
    PWD.outlet_name
)

SELECT
  -- Transaction Identifiers
  PWD.pos_transaction_id,
  PWD.customer_id,
  stg.make_hotel_id(COALESCE(PWD.source_hotel_name, OHM.hotel_name)) AS hotel_id,
  COALESCE(PWD.source_hotel_name, OHM.hotel_name) AS hotel_name,
  SPM.product_id,
  PWD.source_row_no,

  -- Temporal
  PWD.transaction_date,
  PWD.source_transaction_date,

  -- Descriptive Attributes
  PWD.outlet_name,
  PWD.source_item_name,
  COALESCE(SPM.category, PWD.source_category) AS category,
  PWD.source_category,
  PWD.source_payment_method,
  COALESCE(SPY.payment_method, 'Unknown') AS payment_method,

  -- Amounts
  PWD.quantity,
  COALESCE(PWD.source_unit_price_amount, ROUND(PWD.total_amount_idr / NULLIF(PWD.quantity, 0), 2)) AS unit_price_amount,
  PWD.total_amount_idr,

  -- Flags
  PWD.transaction_date >= CAST(GETVARIABLE('extract_date') AS DATE) AS is_after_extract,
  PWD.source_unit_price_amount IS NULL AND PWD.total_amount_idr IS NOT NULL AS is_unit_price_imputed,
  PWD.source_hotel_name IS NULL AND OHM.hotel_name IS NOT NULL AS is_hotel_from_outlet,
  COALESCE(OHM.num_hotels, 0) > 1 AS is_outlet_hotel_conflict,
  SPM.product_id IS NULL AS is_product_unmapped,
  SPY.payment_method IS NULL AND PWD.source_payment_method IS NOT NULL AS is_payment_method_unmapped,
  SPM.category IS NOT NULL AND PWD.source_category IS NOT NULL AND SPM.category <> PWD.source_category AS is_category_mismatch,
  PWD.pos_transaction_id IS NULL OR PWD.transaction_date IS NULL AS is_rejected,
  -- Rejected rows are ranked apart, so an unusable row never hides a valid one.
  COUNT(DISTINCT PWD.row_content_hash) OVER (
    PARTITION BY PWD.pos_transaction_id, (PWD.pos_transaction_id IS NULL OR PWD.transaction_date IS NULL)
  ) > 1 AS is_conflicting_duplicate,
  ROW_NUMBER() OVER (
    PARTITION BY PWD.pos_transaction_id, (PWD.pos_transaction_id IS NULL OR PWD.transaction_date IS NULL)
    ORDER BY PWD.source_row_no DESC
  ) AS version_rank
FROM
  pos_with_dates AS PWD
LEFT JOIN
  outlet_hotel_map AS OHM
  ON OHM.outlet_name = PWD.outlet_name
LEFT JOIN
  stg.seed_product_map AS SPM
  ON SPM.source_value = PWD.source_item_name
LEFT JOIN
  stg.seed_payment_method_map AS SPY
  ON SPY.source_value = PWD.source_payment_method;

CREATE OR REPLACE TABLE stg.pos_transactions AS
SELECT
  -- Transaction Identifiers
  PTY.pos_transaction_id,
  PTY.customer_id,
  PTY.hotel_id,
  PTY.hotel_name,
  PTY.product_id,

  -- Temporal
  PTY.transaction_date,

  -- Descriptive Attributes
  PTY.outlet_name,
  PTY.category,
  PTY.source_category,
  PTY.payment_method,

  -- Amounts
  PTY.quantity,
  PTY.unit_price_amount,
  PTY.total_amount_idr,

  -- Flags
  PTY.is_after_extract,
  PTY.is_unit_price_imputed,

  -- Lineage
  GETVARIABLE('batch_id') AS batch_id,
  PTY.source_row_no
FROM
  stg.pos_typed AS PTY
WHERE
  PTY.version_rank = 1
  AND NOT PTY.is_rejected;

-- Data-quality issues for this batch's POS lines.
INSERT INTO meta.dq_issue (batch_id, source_table, source_row_no, business_key, rule_code, action, detail)
SELECT
  GETVARIABLE('batch_id'),
  'pos_transactions',
  PTY.source_row_no,
  PTY.pos_transaction_id,
  'pos_unparsable_date',
  'rejected',
  'id missing or date in no known format: ' || COALESCE(PTY.source_transaction_date, 'NULL')
FROM
  stg.pos_typed AS PTY
WHERE
  PTY.is_rejected
UNION ALL
SELECT
  GETVARIABLE('batch_id'),
  'pos_transactions',
  PTY.source_row_no,
  PTY.pos_transaction_id,
  'pos_deduplicated',
  'deduplicated',
  'another row with this pos_transaction_id in the batch was kept'
FROM
  stg.pos_typed AS PTY
WHERE
  PTY.version_rank > 1
  AND NOT PTY.is_rejected
UNION ALL
SELECT
  GETVARIABLE('batch_id'),
  'pos_transactions',
  PTY.source_row_no,
  PTY.pos_transaction_id,
  'pos_conflicting_duplicate',
  'flagged',
  'duplicate rows with different content; last row kept'
FROM
  stg.pos_typed AS PTY
WHERE
  PTY.is_conflicting_duplicate
  AND PTY.version_rank = 1
  AND NOT PTY.is_rejected
UNION ALL
SELECT
  GETVARIABLE('batch_id'),
  'pos_transactions',
  PTY.source_row_no,
  PTY.pos_transaction_id,
  'unit_price_imputed',
  'repaired',
  'unit_price missing; set to total_amount / quantity'
FROM
  stg.pos_typed AS PTY
WHERE
  PTY.is_unit_price_imputed
  AND PTY.version_rank = 1
  AND NOT PTY.is_rejected
UNION ALL
SELECT
  GETVARIABLE('batch_id'),
  'pos_transactions',
  PTY.source_row_no,
  PTY.pos_transaction_id,
  'hotel_from_outlet',
  'repaired',
  'hotel_name missing; taken from outlet ' || PTY.outlet_name
FROM
  stg.pos_typed AS PTY
WHERE
  PTY.is_hotel_from_outlet
  AND PTY.version_rank = 1
  AND NOT PTY.is_rejected
UNION ALL
SELECT
  GETVARIABLE('batch_id'),
  'pos_transactions',
  PTY.source_row_no,
  PTY.pos_transaction_id,
  'outlet_hotel_conflict',
  'flagged',
  'outlet ' || PTY.outlet_name || ' appears with more than one hotel'
FROM
  stg.pos_typed AS PTY
WHERE
  PTY.is_outlet_hotel_conflict
  AND PTY.version_rank = 1
  AND NOT PTY.is_rejected
UNION ALL
SELECT
  GETVARIABLE('batch_id'),
  'pos_transactions',
  PTY.source_row_no,
  PTY.pos_transaction_id,
  'unmapped_product',
  'flagged',
  'item not in seeds/product_map.csv: ' || COALESCE(PTY.source_item_name, 'NULL')
FROM
  stg.pos_typed AS PTY
WHERE
  PTY.is_product_unmapped
  AND PTY.version_rank = 1
  AND NOT PTY.is_rejected
UNION ALL
SELECT
  GETVARIABLE('batch_id'),
  'pos_transactions',
  PTY.source_row_no,
  PTY.pos_transaction_id,
  'category_mismatch',
  'flagged',
  'source category ' || PTY.source_category || ' differs from product category ' || PTY.category
FROM
  stg.pos_typed AS PTY
WHERE
  PTY.is_category_mismatch
  AND PTY.version_rank = 1
  AND NOT PTY.is_rejected
UNION ALL
SELECT
  GETVARIABLE('batch_id'),
  'pos_transactions',
  PTY.source_row_no,
  PTY.pos_transaction_id,
  'unmapped_payment_method',
  'flagged',
  'payment method not in seeds/payment_method_map.csv: ' || PTY.source_payment_method
FROM
  stg.pos_typed AS PTY
WHERE
  PTY.is_payment_method_unmapped
  AND PTY.version_rank = 1
  AND NOT PTY.is_rejected;
