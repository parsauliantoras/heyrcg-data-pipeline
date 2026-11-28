-- Pipeline metadata: watermarks, run log, landed files, data-quality issues, report snapshots.
CREATE TABLE IF NOT EXISTS meta.watermark (
  source VARCHAR PRIMARY KEY,
  watermark_at TIMESTAMP NOT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_LOCALTIMESTAMP(),
  updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_LOCALTIMESTAMP()
);

CREATE SEQUENCE IF NOT EXISTS meta.seq_run_id START 1;

CREATE TABLE IF NOT EXISTS meta.run_log (
  run_id INTEGER PRIMARY KEY DEFAULT NEXTVAL('meta.seq_run_id'),
  batch_id VARCHAR NOT NULL,
  command VARCHAR NOT NULL,
  status VARCHAR NOT NULL,
  started_at TIMESTAMP NOT NULL,
  finished_at TIMESTAMP,
  counts JSON
);

CREATE TABLE IF NOT EXISTS meta.landed_file (
  batch_id VARCHAR NOT NULL,
  source_table VARCHAR NOT NULL,
  source_file VARCHAR NOT NULL,
  checksum_sha256 VARCHAR NOT NULL,
  num_rows INTEGER NOT NULL,
  landed_at TIMESTAMP NOT NULL DEFAULT CURRENT_LOCALTIMESTAMP(),
  PRIMARY KEY (batch_id, source_table)
);

-- action: repaired | flagged | deduplicated | rejected (row kept out of staging)
--         | skipped (row staged, but its change is not applied: stale update, tier conflict).
CREATE TABLE IF NOT EXISTS meta.dq_issue (
  batch_id VARCHAR NOT NULL,
  source_table VARCHAR NOT NULL,
  source_row_no INTEGER,
  business_key VARCHAR,
  rule_code VARCHAR NOT NULL,
  action VARCHAR NOT NULL,
  detail VARCHAR,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_LOCALTIMESTAMP()
);

CREATE TABLE IF NOT EXISTS meta.report_snapshot (
  snapshot_name VARCHAR NOT NULL,
  month_start_date DATE NOT NULL,
  hotel_name VARCHAR NOT NULL,
  room_revenue_idr_amount DECIMAL(18, 2),
  fnb_revenue_idr_amount DECIMAL(18, 2),
  total_revenue_idr_amount DECIMAL(18, 2),
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_LOCALTIMESTAMP()
);

CREATE TABLE IF NOT EXISTS meta.batch_reconciliation (
  batch_id VARCHAR NOT NULL,
  source_table VARCHAR NOT NULL,
  num_raw INTEGER NOT NULL,
  num_staged INTEGER NOT NULL,
  num_rejected INTEGER NOT NULL,
  num_deduplicated INTEGER NOT NULL,
  is_balanced BOOLEAN NOT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_LOCALTIMESTAMP(),
  PRIMARY KEY (batch_id, source_table)
);

-- Pipeline-control columns live here, not in the stakeholder-facing mart (one row per business key).
-- fact_bookings: change detection (row_hash, source_updated_at), SCD2 re-key date, and the stored source total,
-- discount and discount basis that staging reads for the per-row discount rule (ADR-0005).
CREATE TABLE IF NOT EXISTS meta.fact_bookings_load_state (
  booking_id VARCHAR PRIMARY KEY,
  booking_as_of_at TIMESTAMP,
  source_updated_at TIMESTAMP NOT NULL,
  row_hash VARCHAR NOT NULL,
  source_revenue_idr_amount DECIMAL(18, 2),
  discount_percentage DECIMAL(9, 4),
  is_discount_in_source_total BOOLEAN,
  batch_id VARCHAR NOT NULL,
  updated_at TIMESTAMP NOT NULL DEFAULT current_localtimestamp()
);

CREATE TABLE IF NOT EXISTS meta.fact_pos_load_state (
  pos_transaction_id VARCHAR PRIMARY KEY,
  row_hash VARCHAR NOT NULL,
  batch_id VARCHAR NOT NULL,
  updated_at TIMESTAMP NOT NULL DEFAULT current_localtimestamp()
);

-- dim_customer SCD1 guard: the source time of the attributes currently stored for each customer.
CREATE TABLE IF NOT EXISTS meta.customer_load_state (
  customer_id VARCHAR PRIMARY KEY,
  scd1_source_updated_at TIMESTAMP NOT NULL,
  batch_id VARCHAR NOT NULL,
  updated_at TIMESTAMP NOT NULL DEFAULT current_localtimestamp()
);
