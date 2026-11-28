-- Product dimension (SCD1) from seeds/product_map.csv. product_sk -1 = unknown.
CREATE OR REPLACE SEQUENCE mart.seq_product_sk START 1;

CREATE OR REPLACE TABLE mart.dim_product (
  product_sk INTEGER PRIMARY KEY DEFAULT nextval('mart.seq_product_sk'),
  product_id VARCHAR NOT NULL UNIQUE,
  product_name VARCHAR NOT NULL,
  category VARCHAR NOT NULL,
  batch_id VARCHAR NOT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT current_localtimestamp(),
  updated_at TIMESTAMP NOT NULL DEFAULT current_localtimestamp()
);

INSERT INTO mart.dim_product (product_sk, product_id, product_name, category, batch_id)
VALUES (-1, 'unknown', 'Unknown', 'Unknown', getvariable('batch_id'));

INSERT INTO mart.dim_product (product_id, product_name, category, batch_id)
SELECT
  SPM.product_id,
  min(SPM.product_name) AS product_name,
  min(SPM.category) AS category,
  getvariable('batch_id') AS batch_id
FROM
  stg.seed_product_map AS SPM
GROUP BY
  SPM.product_id
ORDER BY
  SPM.product_id;
