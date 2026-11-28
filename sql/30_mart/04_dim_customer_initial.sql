-- Customer dimension, SCD2 on loyalty_tier; other attributes SCD1 (docs/specs §6).
-- Initial build: one version per customer from first_valid_from, open-ended, plus the unknown member -1.
CREATE OR REPLACE SEQUENCE mart.seq_customer_sk START 1;

CREATE OR REPLACE TABLE mart.dim_customer (
  customer_sk INTEGER PRIMARY KEY DEFAULT NEXTVAL('mart.seq_customer_sk'),
  customer_id VARCHAR NOT NULL,
  loyalty_tier VARCHAR NOT NULL,
  full_name VARCHAR,
  email VARCHAR,
  is_email_valid BOOLEAN,
  phone VARCHAR,
  city VARCHAR,
  nationality VARCHAR,
  joined_date DATE,
  valid_from TIMESTAMP NOT NULL,
  valid_to TIMESTAMP NOT NULL,
  is_current BOOLEAN NOT NULL,
  version_no INTEGER NOT NULL,
  is_inferred BOOLEAN NOT NULL DEFAULT FALSE,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_LOCALTIMESTAMP(),
  updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_LOCALTIMESTAMP()
);

INSERT INTO mart.dim_customer (
  customer_sk, customer_id, loyalty_tier, full_name, email, is_email_valid, phone, city, nationality,
  valid_from, valid_to, is_current, version_no, is_inferred
)
VALUES (
  -1, 'UNKNOWN', 'Unknown', 'Unknown', 'Unknown', FALSE, 'Unknown', 'Unknown', 'Unknown',
  CAST(GETVARIABLE('first_valid_from') AS TIMESTAMP),
  CAST(GETVARIABLE('open_valid_to') AS TIMESTAMP), TRUE, 1, FALSE
);

INSERT INTO mart.dim_customer (
  customer_id, loyalty_tier, full_name, email, is_email_valid, phone, city, nationality, joined_date,
  valid_from, valid_to, is_current, version_no, is_inferred
)
SELECT
  STC.customer_id,
  STC.loyalty_tier,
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
  stg.customers AS STC
ORDER BY
  STC.customer_id;

-- Source time of the stored SCD1 attributes, for the SCD1 guard on later batches.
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
  stg.customers AS STC;
