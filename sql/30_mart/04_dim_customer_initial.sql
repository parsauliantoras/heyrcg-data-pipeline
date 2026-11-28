-- Customer dimension, SCD2 on loyalty_tier; other attributes SCD1 (docs/specs §6).
-- Initial build: one version per customer from first_valid_from, open-ended, plus the unknown member -1.
CREATE OR REPLACE SEQUENCE mart.seq_customer_sk START 1;

CREATE OR REPLACE TABLE mart.dim_customer (
  customer_sk INTEGER PRIMARY KEY DEFAULT nextval('mart.seq_customer_sk'),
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
  source_updated_at TIMESTAMP NOT NULL,
  batch_id VARCHAR NOT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT current_localtimestamp(),
  updated_at TIMESTAMP NOT NULL DEFAULT current_localtimestamp()
);

INSERT INTO mart.dim_customer (
  customer_sk, customer_id, loyalty_tier, full_name, email, is_email_valid, phone, city, nationality,
  valid_from, valid_to, is_current, version_no, is_inferred, source_updated_at, batch_id
)
VALUES (
  -1, 'UNKNOWN', 'Unknown', 'Unknown', 'Unknown', FALSE, 'Unknown', 'Unknown', 'Unknown',
  CAST(getvariable('first_valid_from') AS TIMESTAMP),
  CAST(getvariable('open_valid_to') AS TIMESTAMP), TRUE, 1, FALSE,
  CAST(getvariable('initial_watermark_at') AS TIMESTAMP), getvariable('batch_id')
);

INSERT INTO mart.dim_customer (
  customer_id, loyalty_tier, full_name, email, is_email_valid, phone, city, nationality, joined_date,
  valid_from, valid_to, is_current, version_no, is_inferred, source_updated_at, batch_id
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
  CAST(getvariable('first_valid_from') AS TIMESTAMP) AS valid_from,
  CAST(getvariable('open_valid_to') AS TIMESTAMP) AS valid_to,
  TRUE AS is_current,
  1 AS version_no,
  FALSE AS is_inferred,
  STC.source_updated_at,
  getvariable('batch_id') AS batch_id
FROM
  stg.customers AS STC
ORDER BY
  STC.customer_id;
