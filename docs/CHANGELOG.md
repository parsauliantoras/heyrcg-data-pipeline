# Changelog

## 2026-11-29
- Mart made stakeholder-facing: business columns + DQ flags + audit only, column comments; pipeline-control columns moved to `meta.fact_bookings_load_state` / `meta.fact_pos_load_state` / `meta.customer_load_state`; revenue columns renamed to `booking_value_idr_amount` and `revenue_idr_amount` (spec §6.1).

## 2026-11-28
- Removed `scripts/load_raw_mysql.py` (local MySQL browse helper, not part of the pipeline; DBeaver opens the DuckDB file directly).
- Revenue now from source totals after discount, per-row `is_discount_in_source_total`, no inferred FX; FX seed removed; 38 non-IDR missing totals flagged `revenue_missing_no_fx` (1f4ddca, [ADR-0005](adr/0005-revenue-from-source-totals-no-inferred-fx.md)).
- Hiring team answers applied as config defaults: revenue after discount, split per night, F&B per staying guest, POS rows after the extract kept (a2bab10).
- Verifier fixes: MERGE `RETURNING` actions checked against planned outcomes (check 07), customer text 'Unknown' not NULL, unmapped payment method logged (83e3948).
- Final-review fixes: late booking overwrite after a same-content resend, Unicode hotel keys, ROW hash, rejected-row ranking, dim_date 2020–2030, batch id validation, safe failed `initial` (1772f04).
- Reconciliation after the MERGE counted stale rows as rejected; new dq action `skipped` (27b80f2).
- Pipeline built: staging, Kimball mart with SCD2 split-in-place, incremental MERGE, idempotency and replay tests, README with Part 4 ([spec](specs/2026-11-28-heyrcg-pipeline-design.md)).
