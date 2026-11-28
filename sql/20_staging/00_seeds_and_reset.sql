-- Load seed mappings and clear this batch's data-quality issues, so a re-run replaces them.
CREATE OR REPLACE TABLE stg.seed_status_map AS
SELECT
  LOWER(TRIM(SSM.source_value)) AS source_value,
  SSM.booking_status
FROM
  READ_CSV(GETVARIABLE('seeds_dir') || '/status_map.csv', all_varchar = true) AS SSM;

CREATE OR REPLACE TABLE stg.seed_fx_rate AS
SELECT
  SFX.currency_code,
  CAST(SFX.effective_from AS DATE) AS effective_from,
  CAST(SFX.fx_rate AS DECIMAL(18, 4)) AS fx_rate
FROM
  READ_CSV(GETVARIABLE('seeds_dir') || '/fx_rate.csv', all_varchar = true) AS SFX;

CREATE OR REPLACE TABLE stg.seed_hotel_map AS
SELECT
  LOWER(TRIM(SHM.source_value)) AS source_value,
  SHM.hotel_name
FROM
  READ_CSV(GETVARIABLE('seeds_dir') || '/hotel_map.csv', all_varchar = true) AS SHM;

DELETE FROM meta.dq_issue
WHERE
  batch_id = GETVARIABLE('batch_id');

-- Hotel business key: slug of the canonical (seed-corrected) name, so an unseen hotel still gets an id.
-- Accents are removed and any run of characters that are not Unicode letters or digits becomes '_',
-- so non-Latin names keep distinct keys; an empty slug becomes NULL.
CREATE OR REPLACE MACRO stg.make_hotel_name(raw_hotel_name) AS
  COALESCE(
    (SELECT SHM.hotel_name FROM stg.seed_hotel_map AS SHM WHERE SHM.source_value = LOWER(TRIM(raw_hotel_name))),
    NULLIF(TRIM(raw_hotel_name), '')
  );

CREATE OR REPLACE MACRO stg.make_hotel_id(canonical_hotel_name) AS
  NULLIF(TRIM(REGEXP_REPLACE(LOWER(STRIP_ACCENTS(canonical_hotel_name)), '[^\p{L}\p{N}]+', '_', 'g'), '_'), '');

-- Amounts: strip a currency word, spaces and thousands separators before casting ("IDR 220,000", "1,000,000").
CREATE OR REPLACE MACRO stg.parse_amount(raw_amount) AS
  TRY_CAST(REGEXP_REPLACE(raw_amount, '(IDR|\s|,)', '', 'g') AS DECIMAL(18, 2));

CREATE OR REPLACE TABLE stg.seed_tier_map AS
SELECT
  LOWER(TRIM(STM.source_value)) AS source_value,
  STM.loyalty_tier
FROM
  READ_CSV(GETVARIABLE('seeds_dir') || '/tier_map.csv', all_varchar = true) AS STM;

CREATE OR REPLACE TABLE stg.seed_product_map AS
SELECT
  LOWER(TRIM(SPM.source_value)) AS source_value,
  SPM.product_id,
  SPM.product_name,
  SPM.category
FROM
  READ_CSV(GETVARIABLE('seeds_dir') || '/product_map.csv', all_varchar = true) AS SPM;

CREATE OR REPLACE TABLE stg.seed_payment_method_map AS
SELECT
  LOWER(TRIM(SPY.source_value)) AS source_value,
  SPY.payment_method
FROM
  READ_CSV(GETVARIABLE('seeds_dir') || '/payment_method_map.csv', all_varchar = true) AS SPY;
