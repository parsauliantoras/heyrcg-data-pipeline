-- Customer SCD2 split rule (docs/specs §7.4). Placeholder until Task 9: creates the empty work tables
-- the later steps read.
CREATE OR REPLACE TABLE stg.customer_applied_events (customer_id VARCHAR, event_at TIMESTAMP);
CREATE OR REPLACE TABLE stg.customer_rekey_window (
  customer_id VARCHAR, old_customer_sk INTEGER, new_customer_sk INTEGER, window_from TIMESTAMP, window_to TIMESTAMP
);
CREATE OR REPLACE TABLE stg.scd2_counts AS
SELECT
  0 AS customers_versions_closed,
  0 AS customers_versions_inserted,
  0 AS customers_new,
  0 AS customers_scd1_updated,
  0 AS customers_noop,
  0 AS late_events;
