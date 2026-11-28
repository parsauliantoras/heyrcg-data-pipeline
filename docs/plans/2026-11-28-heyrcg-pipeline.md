# HeyRCG Pipeline Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A local DuckDB pipeline that stages three dirty sources, builds a Kimball mart with an SCD2 customer dimension, applies the 2024-04-01 delta incrementally and idempotently, and documents every decision.

**Architecture:** Plain SQL files in numbered folders, run in order by a small Python runner that passes config values as DuckDB variables (`SET VARIABLE` / `getvariable()`). Raw → staging (per batch, writes `meta.dq_issue`) → mart. The incremental path runs in one transaction per batch: SCD2 split rule for customers, MERGE for facts, blocking checks, watermark advance.

**Tech Stack:** Python ≥3.12, `uv`, `duckdb>=1.4.5,<1.5`, `pytest`, `pyyaml`.

**Spec:** `docs/specs/2026-11-28-heyrcg-pipeline-design.md` (approved). Section numbers below (§n) refer to it.

## Global Constraints

- DuckDB pinned `duckdb>=1.4.5,<1.5`; Python `>=3.12`; run with `uv run`.
- Schemas: `raw`, `stg`, `mart`, `meta`. DB file `warehouse/heyrcg.duckdb` (git-ignored).
- Initial watermark `2024-03-28 00:00:00` for sources `bookings`, `customers`, `pos_transactions` (watermark keys = `landing.SourceTable` values).
- Initial rows: `source_updated_at = 2024-03-28 00:00:00`; `batch_id = 'initial'`.
- First version of every customer: `valid_from = 1900-01-01 00:00:00`; current `valid_to = 9999-12-31 00:00:00`.
- Unknown member key `-1` in every dimension; dim_date range `2023-10-01..2024-12-31`.
- Revenue default "as given by source", null filled with gross; never imputed for `cancelled`/`no_show`.
- `revenue_statuses` default `("confirmed", "checked_in", "checked_out")`.
- Every MERGE source is deduplicated; updates only when `row_hash IS DISTINCT FROM`.
- Watermark never accepts/rejects rows (owner decision, departs from brief R3.1 wording).
- SQL follows the FitHub SQL standard (uppercase keywords, 3-letter uppercase aliases, descriptive CTE names, one column per line, explicit join types, no `SELECT *` in models). Python follows python-dev-standards (double quotes, no `else`, no logic in `return`, one-line docstrings, constants in `heyrcg/constants.py`, enums for closed sets, qualified imports).
- Exit codes: `0` ok, `1` blocking check failed, `2` batch conflict (applied batch with different checksum).

## Review Focus

1. **A delta CSV with an unexpected/extra column or a missing optional column** → loads by header name; missing columns NULL; extra columns ignored with a warning. Test in Task 2.
2. **An empty delta file (header only)** → batch applies with 0 changes, watermark unchanged, run_log row written. Test in Task 8.
3. **Running `incremental` before `initial`** → clear error "run `heyrcg initial` first", exit 1, no partial state. Test in Task 8.
4. **A booking whose hotel name is not in dim_hotel** (new hotel in a delta) → hotel added to dim_hotel (SCD1 insert), never mapped to -1 silently. Test in Task 8.
5. **Non-ASCII / quoted commas in names and amounts** ("IDR 220,000", names with commas) → parsed intact. Test in Task 2 (raw) and Task 5 (amount).

---

## File structure

```
pyproject.toml, .gitignore, README.md
data/initial/*.csv, data/delta/*.csv                 (moved from root)
scripts/load_raw_mysql.py                            (modified: reads data/)
seeds/status_map.csv, tier_map.csv, product_map.csv, payment_method_map.csv, fx_rate.csv, hotel_map.csv
heyrcg/__init__.py
heyrcg/constants.py      paths, schema names, initial values
heyrcg/config.py         PipelineConfig + enums
heyrcg/runner.py         SqlRunner: set variables, run file / directory
heyrcg/landing.py        land CSVs into raw, checksums, delta discovery
heyrcg/checks.py         run sql/90_checks, raise on failure
heyrcg/pipeline.py       run_initial, run_incremental, rebuild
heyrcg/cli.py            argparse entry point `heyrcg`
sql/00_meta/  01_schemas.sql 02_meta_tables.sql
sql/10_raw/   01_raw_tables.sql
sql/20_staging/ 01_stg_bookings.sql 02_stg_customers.sql 03_stg_customer_events.sql 04_stg_pos.sql 09_dq_reconcile.sql
sql/30_mart/  01_dim_date.sql 02_dim_hotel.sql 03_dim_product.sql 04_dim_customer_initial.sql 05_fact_bookings_initial.sql 06_fact_pos_initial.sql 07_report_views.sql
sql/40_incremental/ 01_dim_hotel_upsert.sql 02_customer_scd2.sql 03_inferred_members.sql 04_fact_bookings_merge.sql 05_fact_rekey.sql 06_watermark_advance.sql
sql/90_checks/ one file per blocking check, each returns violating rows
tests/__init__.py, tests/conftest.py
tests/unit/        test_config.py test_runner.py test_landing.py
tests/integration/ test_initial.py test_staging.py test_mart.py test_incremental_bookings.py test_customer_scd2.py test_idempotency.py test_budgets.py
tests/mocks/data/scenarios/late_file_fixtures.yaml
docs/adr/0001..0004
```

---

### Task 1: Repo bootstrap, config and SQL runner

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `heyrcg/__init__.py`, `heyrcg/constants.py`, `heyrcg/config.py`, `heyrcg/runner.py`, `heyrcg/cli.py` (skeleton), `tests/__init__.py`, `tests/unit/__init__.py`, `tests/unit/test_config.py`, `tests/unit/test_runner.py`
- Move: 6 CSVs → `data/initial/` (4 raw) and `data/delta/` (2 delta)
- Modify: `scripts/load_raw_mysql.py` (glob `data/**/*.csv`)

**Interfaces — Produces:**
- `constants.PROJECT_DIR, DATA_INITIAL_DIR, DATA_DELTA_DIR, SQL_DIR, SEEDS_DIR, WAREHOUSE_PATH: Path`; `INITIAL_BATCH_ID = "initial"`; `INITIAL_WATERMARK_AT = "2024-03-28 00:00:00"`; `FIRST_VALID_FROM = "1900-01-01 00:00:00"`; `OPEN_VALID_TO = "9999-12-31 00:00:00"`; `EXTRACT_DATE = "2024-03-28"`.
- `config.RevenueBasis(StrEnum)`: `GROSS="gross"`, `NET="net"`; `MonthBasis`: `CHECK_IN="check_in"`, `STAY_NIGHT="stay_night"`; `GuestBasis`: `POS_CUSTOMER="pos_customer"`, `STAYING_GUEST="staying_guest"`.
- `config.PipelineConfig` (frozen dataclass) fields with defaults: `revenue_fill_basis=RevenueBasis.GROSS`, `revenue_statuses=("confirmed","checked_in","checked_out")`, `revenue_month_basis=MonthBasis.CHECK_IN`, `fnb_guest_basis=GuestBasis.POS_CUSTOMER`, `include_after_extract_pos=False`, `extract_lookback_days=1`; method `to_sql_variables(self) -> dict[str, object]`.
- `runner.SqlRunner(connection: duckdb.DuckDBPyConnection)`; `set_variables(self, variables: dict[str, object]) -> None`; `run_file(self, sql_path: Path) -> None`; `run_directory(self, directory: Path) -> list[Path]` (files sorted by name, returns the files run).

- [ ] **Step 1:** `git init`; create `.gitignore` (`warehouse/`, `.venv/`, `__pycache__/`, `.mysql.cnf`, `.pytest_cache/`); move CSVs with `git mv` after first add, or plain `mv` before; update `scripts/load_raw_mysql.py` to glob `data/initial/*.csv` and `data/delta/*.csv`.
- [ ] **Step 2:** `pyproject.toml`: project `heyrcg`, `requires-python = ">=3.12"`, deps `duckdb>=1.4.5,<1.5`; dev deps `pytest`, `pyyaml`; script `heyrcg = "heyrcg.cli:main"`. Run `uv sync` → succeeds.
- [ ] **Step 3: Write failing tests**
  - `test_config.py::TestPipelineConfigDefaults::test_to_sql_variables_defaults` — asserts `PipelineConfig().to_sql_variables() == {"revenue_fill_basis": "gross", "revenue_statuses": ["confirmed","checked_in","checked_out"], "revenue_month_basis": "check_in", "fnb_guest_basis": "pos_customer", "include_after_extract_pos": False, "extract_lookback_days": 1, "extract_date": "2024-03-28", "initial_watermark_at": "2024-03-28 00:00:00", "first_valid_from": "1900-01-01 00:00:00", "open_valid_to": "9999-12-31 00:00:00"}`.
  - `test_runner.py::TestSqlRunner::test_run_file_reads_variables` — temp SQL file `CREATE TABLE t AS SELECT getvariable('batch_id') AS batch_id;` after `set_variables({"batch_id": "initial"})` → `SELECT batch_id FROM t` == `[("initial",)]`.
  - `test_run_directory_runs_in_name_order` — files `02_b.sql` inserts 2, `01_a.sql` creates table and inserts 1 → rows in order `[1, 2]`; returned list names `["01_a.sql","02_b.sql"]`.
  - `test_set_variables_list_value` — list variable usable with `UNNEST(getvariable('statuses'))`.
- [ ] **Step 4:** Run `uv run pytest tests/unit -v` → FAIL (import errors).
- [ ] **Step 5:** Implement `constants.py`, `config.py`, `runner.py`. Runner sets each variable with `SET VARIABLE name = ?` is not parameterisable → build the literal via `connection.execute("SET VARIABLE " + name + " = $value", {"value": value})`; verify DuckDB accepts a prepared parameter there; if not, render with a small `_render_sql_literal(value) -> str` (strings quoted with `''` escaping, lists as `[...]`, bools `TRUE/FALSE`).
- [ ] **Step 6:** `uv run pytest tests/unit -v` → PASS.
- [ ] **Step 7:** Commit (include spec, plan, `docs/`): `git add -A && git commit -m "chore: bootstrap heyrcg package, config and SQL runner"`.

### Task 2: Meta tables and raw landing

**Files:** Create `sql/00_meta/01_schemas.sql`, `02_meta_tables.sql`, `sql/10_raw/01_raw_tables.sql`, `heyrcg/landing.py`, `tests/unit/test_landing.py`.

**Interfaces — Produces:**
- Tables: `meta.watermark(source VARCHAR PK, watermark_at TIMESTAMP, created_at, updated_at)`; `meta.run_log(run_id INTEGER PK from sequence, batch_id, command, status, started_at, finished_at, counts JSON)`; `meta.landed_file(batch_id, source_table, source_file, checksum_sha256, num_rows, landed_at, PK(batch_id, source_table))`; `meta.dq_issue(batch_id, source_table, source_row_no INTEGER, business_key VARCHAR, rule_code VARCHAR, action VARCHAR, detail VARCHAR, created_at)`; `meta.report_snapshot(snapshot_name, month_start DATE, hotel_name, room_revenue_idr_amount, fnb_revenue_idr_amount, total_revenue_idr_amount, created_at)`.
- Raw tables (all VARCHAR + `batch_id, source_file, source_row_no INTEGER, loaded_at TIMESTAMP`): `raw.bookings` (18 initial columns + `updated_at`), `raw.customers` (8 + `updated_at`), `raw.pos_transactions` (12), `raw.marketing_performance`. Column names = source header names exactly.
- `landing.SourceTable(StrEnum)`: `BOOKINGS="bookings"`, `CUSTOMERS="customers"`, `POS_TRANSACTIONS="pos_transactions"`, `MARKETING_PERFORMANCE="marketing_performance"`.
- `landing.LandedFile` dataclass: `source_table: SourceTable, source_file: str, checksum_sha256: str, num_rows: int`.
- `landing.compute_file_checksum(csv_path: Path) -> str`.
- `landing.discover_initial_files(directory: Path) -> dict[SourceTable, Path]` (`raw_<entity>.csv`).
- `landing.discover_delta_files(directory: Path, batch_id: str) -> dict[SourceTable, Path]` (`delta_<entity>_<batch_id>.csv`).
- `landing.land_file(connection, batch_id: str, source_table: SourceTable, csv_path: Path) -> LandedFile` — deletes `raw.<table>` rows of the batch, inserts via `read_csv(path, all_varchar=true, header=true, union_by_name=true)` selecting the raw table's columns by name (missing → NULL; extra columns ignored + `LOGGER.warning`), `source_row_no` = file line order starting at 1, upserts `meta.landed_file`.

- [ ] **Step 1: Failing tests** (`test_landing.py`, using a temp DuckDB with meta + raw DDL applied by `SqlRunner`):
  - `test_land_file_initial_counts` (parametrized) — real files: bookings 3200, customers 850, pos 12059, marketing 1600; `LandedFile.num_rows` equals `SELECT COUNT(*)`.
  - `test_land_file_delta_counts` — delta bookings 60 (and `updated_at` non-null on all 60), delta customers 18.
  - `test_land_file_twice_does_not_duplicate` — landing the same file twice → still 3200.
  - `test_land_file_quoted_amount_intact` — `pos_transaction_id='POS-000004'` → `total_amount == "IDR 220,000"`.
  - `test_land_file_missing_and_extra_columns` — temp CSV with header `BookingID,extra_col` → row lands, `hotel_name IS NULL`, warning logged (`caplog`).
  - `test_discover_delta_files` — `discover_delta_files(DATA_DELTA_DIR, "2024-04-01")` keys == `{BOOKINGS, CUSTOMERS}`.
  - `test_compute_file_checksum_stable` — same file twice → equal 64-char hex.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement SQL + `landing.py`. **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat: meta tables and raw landing with checksums`.

### Task 3: Seeds and bookings staging

**Files:** Create `seeds/status_map.csv` (`source_value,status` — lower-trimmed source spellings → `confirmed|checked_in|checked_out|cancelled|no_show`; `completed→checked_out`, `cnx|cancel|canceled|cancelled→cancelled`), `seeds/fx_rate.csv` (`currency_code,effective_from,fx_rate`: `IDR,2024-03-28,1`; `USD,2024-03-28,15800`; `SGD,2024-03-28,11700`; `AUD,2024-03-28,10200`; `AUD,2024-04-01,10400`), `seeds/hotel_map.csv` (`source_value,hotel_name` — spelling variants only → canonical name; `hotel_id` = slug of the lower-trimmed canonical name, e.g. `the_mulia_nusa_dua`, so an unseen hotel still gets an id), `sql/20_staging/01_stg_bookings.sql`, `tests/integration/__init__.py`, `tests/conftest.py`, `tests/integration/test_staging.py`.

Build the full status spelling list by running `SELECT DISTINCT lower(trim(booking_status)) FROM raw.bookings` over initial + delta; every value must map (21 spellings).

**Interfaces:**
- Consumes: raw tables (Task 2), variables `batch_id`, `batch_extract_date` (DATE; `2024-03-28` for initial, the batch id date for deltas), `revenue_fill_basis`, `revenue_statuses`.
- Produces `stg.bookings` (rows of the current batch only): `booking_id, customer_id, hotel_id, check_in_date, check_out_date, source_check_out_date, num_nights, room_type, channel, booking_source, booking_status, currency_code, is_loyalty_member BOOLEAN, rate_per_night_amount DECIMAL(18,2), discount_percentage DECIMAL(9,4), fx_rate DECIMAL(18,4), source_revenue_idr_amount, gross_room_revenue_idr_amount, net_room_revenue_idr_amount, revenue_idr_amount, recognised_revenue_idr_amount DECIMAL(18,2), is_revenue_imputed BOOLEAN, is_checkout_repaired BOOLEAN, booking_created_at TIMESTAMP, source_updated_at TIMESTAMP, batch_id, source_row_no`.
- Seeds loaded into `stg.seed_<name>` tables by `01_stg_bookings.sql` header (or a `00_seeds.sql` in `20_staging`), reading `getvariable('seeds_dir')`.
- `conftest.py` fixtures: `warehouse_connection(tmp_path)` (fresh DB with meta/raw DDL), `initial_warehouse` (session-scoped: runs `pipeline.run_initial` once into a tmp file; available from Task 7 — until then staging tests land + stage directly via runner).
- dq rule codes written: `booking_deduplicated` (deduplicated), `checkout_before_checkin` (repaired), `revenue_imputed` (repaired), `unmapped_status` (flagged), `possible_duplicate_booking` (flagged), `unparsable_value` (flagged), `missing_business_key` (rejected).

- [ ] **Step 1: Failing tests** (`test_staging.py::TestStagingBookingsInitial`, initial batch):
  - `test_stg_bookings_row_count` — 3200 rows, 3200 distinct `booking_id`.
  - `test_stg_bookings_status_counts` — `{confirmed:1536, checked_in:655, checked_out:391, cancelled:505, no_show:113}`; 0 `unknown`.
  - `test_stg_bookings_checkout_repaired` — 122 rows `is_checkout_repaired`; all rows `check_out_date = check_in_date + num_nights`; 122 `dq_issue` rows `checkout_before_checkin/repaired`.
  - `test_stg_bookings_revenue_imputed_never_for_cancelled` — 0 rows with `is_revenue_imputed AND booking_status IN ('cancelled','no_show')`; imputed rows: `revenue_idr_amount = gross_room_revenue_idr_amount`.
  - `test_stg_bookings_revenue_as_given` — where `source_revenue_idr_amount IS NOT NULL`, `revenue_idr_amount = source_revenue_idr_amount`.
  - `test_stg_bookings_recognised_revenue` — `recognised_revenue_idr_amount = 0` for every cancelled/no_show row.
  - `test_stg_bookings_possible_duplicates_flagged` — `dq_issue` business keys for `possible_duplicate_booking` ⊇ `{BKG-00879, BKG-03055, BKG-01747, BKG-03126}`.
  - `TestStagingBookingsDelta::test_delta_dedup` (batch `2024-04-01`) — 57 rows; 3 `booking_deduplicated` dq rows; BKG-00002 row has `booking_status='cancelled'`, `source_revenue_idr_amount=0`.
  - `test_delta_fx_aud_10400` — delta AUD rows `fx_rate = 10400`; initial AUD rows `10200`.
- [ ] **Step 2:** Run → FAIL. **Step 3:** Implement seeds + SQL (CTEs: `bookings_batch_typed`, `bookings_batch_deduplicated` via `ROW_NUMBER()` subquery-free `QUALIFY`, `bookings_with_fx`, final). **Step 4:** Run → PASS.
- [ ] **Step 5:** Commit `feat: bookings staging with status, revenue and checkout rules`.

### Task 4: Customers staging and customer events

**Files:** Create `seeds/tier_map.csv` (`source_value,loyalty_tier`: lower-trimmed `bronze|silver|gold|platinum` → title case), `sql/20_staging/02_stg_customers.sql`, `03_stg_customer_events.sql`; extend `tests/integration/test_staging.py`.

**Interfaces — Produces:**
- `stg.customers` (one row per `customer_id` in the batch; SCD1 survivor): `customer_id, full_name, email, is_email_valid, phone, city, nationality, joined_date, loyalty_tier ('Unknown' when blank), source_updated_at, batch_id, source_row_no`. Survivor order: `source_updated_at DESC NULLS LAST, is_email_valid DESC, num_non_null_fields DESC, source_row_no DESC`. (Use the real raw column names from `raw_customers.csv` header.)
- `stg.customer_events` (every distinct `(customer_id, source_updated_at, loyalty_tier)` of the batch, exact duplicates dropped): `customer_id, event_at TIMESTAMP, loyalty_tier, batch_id, source_row_no`. For the initial batch: one event per customer at `getvariable('initial_watermark_at')`.
- dq rule codes: `customer_deduplicated`, `invalid_email` (flagged), `tier_conflict_same_timestamp` (rejected: same customer + same `updated_at` + different tiers → none of those rows becomes an event).

- [ ] **Step 1: Failing tests:**
  - `TestStagingCustomersInitial::test_stg_customers_dedup` — 800 rows; 50 `customer_deduplicated` dq rows.
  - `test_stg_customers_unknown_tier` — tiers ⊆ `{Bronze,Silver,Gold,Platinum,Unknown}`; count of `Unknown` > 0.
  - `test_stg_customers_email_lowered` — no email with upper case or leading/trailing space.
  - `TestStagingCustomersDelta::test_customer_events_delta` — 17 events (18 rows − 1 exact duplicate of CUST00010; CUST00010 keeps 2 events: 03-28 08:00 Gold and 03-31 11:30 Platinum; CUST00006 keeps 2); `stg.customers` 15 rows.
  - `test_customer_events_tier_cleaned` — CUST00012 event tier `Gold`, CUST00020 `Silver`.
- [ ] **Step 2–4:** FAIL → implement → PASS.
- [ ] **Step 5:** Commit `feat: customer staging and tier events`.

### Task 5: POS staging

**Files:** Create `seeds/product_map.csv` (`source_value,product_id,product_name,category` — 30 lower-trimmed spellings → 15 products; build from `SELECT DISTINCT lower(trim(item_name))`), `seeds/payment_method_map.csv` (7 → 5), `sql/20_staging/04_stg_pos.sql`, `09_dq_reconcile.sql`; extend `test_staging.py`.

**Interfaces — Produces** `stg.pos_transactions`: `pos_transaction_id, customer_id (NULL allowed), hotel_id, outlet_name, transaction_date DATE, product_id, category, source_category, payment_method, quantity INTEGER, unit_price_amount, total_amount_idr DECIMAL(18,2), is_after_extract BOOLEAN, batch_id, source_row_no`.
- Date parse order: ISO `%Y-%m-%d`; `%Y%m%d` (8 digits); `%d %b %Y`; `-` form `%m-%d-%Y`; `/` form `%d/%m/%Y`; use `try_strptime` with regex guards per form (spec gotcha: validate format before casting). Unparsable → `pos_unparsable_date` rejected.
- Amount: `TRY_CAST(regexp_replace(total_amount, '(IDR|\s|,)', '', 'g') AS DECIMAL(18,2))`.
- `hotel_id` blank → from outlet map built in-query (`outlet_name → hotel_id` where both present; outlets with >1 hotel → `outlet_hotel_conflict` flagged).
- `is_after_extract = transaction_date >= getvariable('extract_date')::DATE`.
- dq rule codes: `pos_deduplicated` (also written for the removed row of a conflicting duplicate), `pos_conflicting_duplicate` (flagged), `pos_unparsable_date` (rejected), `unit_price_imputed` (repaired), `hotel_from_outlet` (repaired), `category_mismatch` (flagged), `unmapped_product` (flagged).
- `09_dq_reconcile.sql` creates view `meta.v_batch_reconciliation(batch_id, source_table, num_raw, num_staged, num_rejected, num_deduplicated, is_balanced)`.

- [ ] **Step 1: Failing tests:**
  - `test_stg_pos_row_count` — 11719 rows; 340 `pos_deduplicated`; 0 rejected.
  - `test_stg_pos_date_range` — min `2024-01-01`, max `2024-03-31`.
  - `test_stg_pos_month_first_dash` — the raw row with `transaction_date='03-15-2024'`-style value parses to March 15 (pick a real id from the file with second field > 12).
  - `test_stg_pos_amount_clean` — `POS-000004` total `220000.00`; no NULL totals.
  - `test_stg_pos_hotel_filled` — 0 rows with NULL `hotel_id`.
  - `test_stg_pos_products_mapped` — 15 distinct `product_id`; 0 `unmapped_product`.
  - `test_stg_pos_after_extract_count` — measure `COUNT(*) WHERE is_after_extract` once (≥ 424: rows dated 03-29..03-31 plus 03-28), then hard-code the exact number in the test and the README.
  - `test_reconciliation_balanced` (parametrized: bookings/customers/pos initial, bookings/customers delta — no POS delta exists) — `is_balanced` true and `num_raw > 0`.
- [ ] **Step 2–4:** FAIL → implement → PASS.
- [ ] **Step 5:** Commit `feat: POS staging with multi-format dates and amount cleaning`.

### Task 6: Dimensions (initial)

**Files:** Create `sql/30_mart/01_dim_date.sql`, `02_dim_hotel.sql`, `03_dim_product.sql`, `04_dim_customer_initial.sql`, `tests/integration/test_mart.py`.

**Interfaces — Produces:**
- `mart.dim_date(date_key INTEGER PK (YYYYMMDD, -1 unknown), calendar_date, year_no, quarter_no, month_no, month_name, month_start_date, day_of_month, day_of_week_no, day_name, is_weekend, created_at, updated_at)` for `2023-10-01..2024-12-31`.
- `mart.dim_hotel(hotel_sk INTEGER PK, hotel_id VARCHAR UNIQUE, hotel_name, batch_id, created_at, updated_at)` + `-1 / 'unknown' / 'Unknown'`.
- `mart.dim_product(product_sk, product_id UNIQUE, product_name, category, ...audit)` + `-1`.
- `mart.dim_customer(customer_sk INTEGER PK DEFAULT nextval('mart.seq_customer_sk'), customer_id, loyalty_tier, full_name, email, is_email_valid, phone, city, nationality, joined_date, valid_from TIMESTAMP, valid_to TIMESTAMP, is_current BOOLEAN, version_no INTEGER, is_inferred BOOLEAN, source_updated_at TIMESTAMP, batch_id, created_at, updated_at)` + `-1` unknown member (`valid_from` first, `valid_to` open, `is_current` true).
- Initial dim_customer: one version per staged customer, `valid_from = first_valid_from`, `source_updated_at = initial_watermark_at`.

- [ ] **Step 1: Failing tests** (`TestDimensionsInitial`):
  - `test_dim_date_range` — 458 rows + 1 unknown; min `20231001`, max `20241231`.
  - `test_dim_hotel_six` — 6 hotels + `-1`.
  - `test_dim_customer_initial` — 800 customers + `-1`, all `version_no=1`, `is_current`, `valid_from=1900-01-01`.
  - `test_dim_product_fifteen` — 15 + `-1`.
- [ ] **Step 2–4:** FAIL → implement → PASS. **Step 5:** Commit `feat: initial dimensions`.

### Task 7: Facts, report views, blocking checks, `heyrcg initial`

**Files:** Create `sql/30_mart/05_fact_bookings_initial.sql`, `06_fact_pos_initial.sql`, `07_report_views.sql`, `sql/90_checks/*.sql`, `heyrcg/checks.py`, `heyrcg/pipeline.py` (`run_initial`), `heyrcg/cli.py` (`initial`, `check`); extend `test_mart.py`; create `tests/integration/test_initial.py`.

**Interfaces — Produces:**
- `mart.fact_bookings` (§6; PK `booking_id`; created ordered by `booking_created_at`), with `customer_sk` resolved `valid_from <= booking_created_at < valid_to`, missing customer → inferred member (Task 9 creates them for deltas; initial has 0 orphans), `row_hash = md5(concat_ws('|', <all business columns>))`.
- `mart.fact_pos_transactions` (§6; PK `pos_transaction_id`; ordered by `transaction_date`), `customer_sk = -1` when `customer_id` NULL.
- Views `mart.rpt_monthly_revenue_by_hotel(month_start_date, hotel_name, room_revenue_idr_amount, fnb_revenue_idr_amount, total_revenue_idr_amount)` and `mart.rpt_fnb_revenue_per_guest(month_start_date, hotel_name, known_customer_fnb_revenue_idr_amount, unattributed_fnb_revenue_idr_amount, num_guests, fnb_revenue_per_guest_idr_amount)`, both reading the config variables (month basis, statuses, guest basis, `include_after_extract_pos`).
- Mart tables declare PRIMARY KEY constraints, so DuckDB enforces key uniqueness itself (no separate PK check). Each `sql/90_checks/NN_<name>.sql` is one `SELECT` returning violating rows for invariants no constraint enforces: `02_fact_fk_resolves`, `03_scd2_no_overlap`, `04_scd2_one_current`, `05_loyalty_tier_accepted`, `06_merge_source_unique` and `07_merge_count_balance` (both read staging tables that always exist after Task 7: create `stg.fact_bookings_merge_source` and `stg.merge_result` empty in the initial build). `07`: `inserted + updated + skipped_stale + skipped_unchanged = COUNT(*) FROM stg.bookings` for the current batch.
- `checks.CheckFailure` dataclass `check_name: str, num_violations: int`; `checks.find_check_failures(connection) -> list[CheckFailure]`; `checks.CheckFailedError(Exception)`; `checks.assert_checks_pass(connection) -> None`.
- `pipeline.RunSummary` dataclass `batch_id: str, command: str, counts: dict[str, int]`.
- `pipeline.run_initial(connection, config: PipelineConfig) -> RunSummary` — creates schemas/meta/raw, lands initial files, stages, builds mart, seeds watermarks, runs checks, writes `report_snapshot('after_initial')` and a `run_log` row, all in one transaction.
- `cli.main(argv: list[str] | None = None) -> int`.

- [ ] **Step 1: Failing tests:**
  - `test_initial.py::test_run_initial_counts` — `fact_bookings` 3200, `fact_pos_transactions` 11719, watermarks 3 rows all `2024-03-28 00:00:00`, `run_log` 1 row `status='succeeded'`.
  - `test_run_initial_checks_pass` — `find_check_failures` == `[]`.
  - `test_check_detects_violation` (parametrized) — on a copy: insert an overlapping second version for one customer → names `03_scd2_no_overlap`; set a fact `customer_sk` to 999999 → names `02_fact_fk_resolves`; insert a fake `stg.merge_result` row → names `07_merge_count_balance` (proves each check can fail).
  - `test_fact_bookings_customer_asof` — every `customer_sk` joins to a dim row whose `customer_id` equals the staged `customer_id`.
  - `test_rpt_monthly_revenue_by_hotel_shape` — 3 months × 6 hotels; `total = room + fnb`.
  - `test_rpt_fnb_excludes_after_extract_by_default` — sum of fnb revenue in March view == sum over `fact_pos_transactions` March rows with `NOT is_after_extract` and the view's attribution rule.
  - `test_cli_initial_exit_zero` — `cli.main(["initial", "--db", str(tmp)]) == 0`.
- [ ] **Step 2–4:** FAIL → implement → PASS. **Step 5:** `uv run heyrcg initial` on the real data (sample run gate) → counts as above. **Step 6:** Commit `feat: facts, report views, checks and initial command`.

### Task 8: Incremental bookings (MERGE, watermark, run_log, batch guard)

**Files:** Create `sql/40_incremental/01_dim_hotel_upsert.sql`, `03_inferred_members.sql`, `04_fact_bookings_merge.sql`, `06_watermark_advance.sql`; `pipeline.run_incremental`; `cli incremental`; `tests/integration/test_incremental_bookings.py`.

**Interfaces — Produces:**
- `pipeline.BatchConflictError(Exception)`; `pipeline.InitialLoadMissingError(Exception)`.
- `pipeline.run_incremental(connection, config, batch_id: str, delta_dir: Path = DATA_DELTA_DIR) -> RunSummary` — order §7.1. Before landing: if `meta.landed_file` has the batch with a different checksum → `BatchConflictError`; if `meta.watermark` empty → `InitialLoadMissingError`. Counts keys: `bookings_staged, bookings_inserted, bookings_updated, bookings_skipped_stale, bookings_skipped_unchanged, bookings_deduplicated, customers_versions_closed, customers_versions_inserted, customers_new, customers_scd1_updated, customers_noop, late_events, facts_rekeyed`.
- Order inside `run_incremental` is fixed now even though `02_customer_scd2.sql` and `05_fact_rekey.sql` arrive in Task 9: land → stage → `01_dim_hotel_upsert` → `02_customer_scd2` (an empty placeholder file in this task) → `03_inferred_members` (only after the SCD2 step; also writes `orphan_customer_id` dq rows: booking `customer_id` not in `mart.dim_customer`) → `04_fact_bookings_merge` → `05_fact_rekey` (placeholder) → checks → `06_watermark_advance`.
- `04_fact_bookings_merge.sql`: builds `stg.fact_bookings_merge_source` (dim keys + `row_hash`), writes `stale_update` dq rows (not newer AND hash differs), MERGE per §7.3 with `RETURNING merge_action` captured into `stg.merge_result`.
- Watermark advance per §7.2 (`GREATEST`).
- CLI exit codes: `BatchConflictError` → 2; `CheckFailedError`/`InitialLoadMissingError` → 1.

- [ ] **Step 1: Failing tests** (each on a fresh copy of `initial_warehouse`):
  - `test_incremental_booking_counts` — `bookings_staged=57, inserted=50, updated=6, skipped_stale=1, skipped_unchanged=0, deduplicated=3`.
  - `test_updated_bookings` — the 6 updated ids are exactly `{BKG-00002, BKG-00003, BKG-00006, BKG-00010, BKG-00011, BKG-00013}`; BKG-00010 `num_nights=6`, `check_out_date=2024-03-24`.
  - `test_stale_booking_not_applied` — BKG-00012 still `checked_in`; dq row `stale_update` for BKG-00012.
  - `test_bookings_watermark_after_delta` — bookings `2024-03-31 20:57:00`, pos_transactions `2024-03-28 00:00:00`.
  - `test_march_revenue_change` — diff of `report_snapshot` after_initial vs after_2024-04-01, room revenue, March: Alaya Ubud `+7264738`, Bisma Eight `-18948480`, The Mulia Nusa Dua = room revenue of BKG-10048 + BKG-10050 from the delta file, Katamama/Komaneka/The Layar `0` (tolerance ±1 IDR for decimal rounding).
  - `test_batch_conflict_exit_code` — modify a copy of the delta file (drop a row), same batch id → `cli.main([...]) == 2`, DB unchanged.
  - `test_incremental_before_initial` — empty DB → `InitialLoadMissingError`; CLI exit 1.
  - `test_empty_delta_file` — header-only delta files as batch `2024-04-02` → all counts 0, watermarks unchanged, run_log row `succeeded`.
  - `test_new_hotel_in_delta` — delta with an unseen hotel name → new dim_hotel row, fact `hotel_sk != -1`.
  - `test_rollback_on_check_failure` — monkeypatch `checks.find_check_failures` to return a failure → `CheckFailedError`; `fact_bookings` count and watermarks equal pre-run values.
- [ ] **Step 2–4:** FAIL → implement → PASS. Customer assertions live in Task 9. **Step 5:** Commit `feat: incremental fact_bookings merge with watermark and batch guard`.

### Task 9: Customer SCD2 split rule and fact re-key

**Files:** Create `sql/40_incremental/02_customer_scd2.sql`, `05_fact_rekey.sql`; `tests/integration/test_customer_scd2.py`, `tests/mocks/data/scenarios/late_file_fixtures.yaml`.

**Algorithm (set-based, §7.4)** — the step the signature does not determine:
```
events     = stg.customer_events (cleaned, exact dups dropped)
covering   = for each event e: the dim version V with V.customer_id = e.customer_id
             AND V.valid_from <= e.event_at < V.valid_to
collapse   = among the events of one customer that fall in the same V, in event_at
             order, keep only events whose tier differs from the previous KEPT tier
             (start: V.loyalty_tier). Dropped events are the no-ops. This keeps
             A -> B -> A inside one A version as two splits.
apply the kept events of each V together with LEAD over kept events (no loops):
each new version gets valid_to = LEAD(event_at), the last one gets old V.valid_to:
   next W = version starting at old V.valid_to
   if W exists and W.loyalty_tier = e.loyalty_tier:
        W.valid_from = e.event_at                      (extend backward)
   else:
        insert V' (tier = e.loyalty_tier, valid_from = e.event_at, valid_to = <see above>)
   V.valid_to = first kept event_at in V; is_current = (valid_to = open_valid_to)
   record rekey window (customer_id, old_sk = V.customer_sk, new_sk, window_from, window_to)
new customers (no V): insert version 1 at first_valid_from with first event tier,
   remaining events of the batch split from there
inferred rows: overwrite attributes + tier in place, is_inferred = false, no new version
SCD1: if latest event updated_at > stored source_updated_at -> write attributes to all versions
version_no = ROW_NUMBER() OVER (PARTITION BY customer_id ORDER BY valid_from)
```
`05_fact_rekey.sql`: one `UPDATE` per fact from `stg.customer_rekey_window`, predicate `customer_sk = old_sk AND <as-of date> >= window_from AND <as-of date> < window_to`.

- [ ] **Step 1: Failing tests:**
  - `test_scd2_counts_delta` — `customers_versions_closed=7` (existing dim rows whose `valid_to` changed: CUST00001, 06, 10, 12, 16, 20, 24 — CUST00006's Silver row is closed once), `customers_versions_inserted=8` (CUST00006 adds 2), customers_new=6, customers_scd1_updated=2, customers_noop=1` (noop = event with the same tier and no SCD1 difference: CUST00010 03-28 08:00; CUST00002/CUST00011 count as SCD1 updates, not noop).
  - `test_cust00006_three_versions` — tiers in order `[Silver, Gold, Platinum]`, `valid_from` `[1900-01-01, 2024-03-30 10:30, 2024-03-31 18:10]`, only last current.
  - `test_cust00010_two_versions` — `[Gold, Platinum]`, Platinum from `2024-03-31 11:30`.
  - `test_cust00001_unknown_to_bronze` — `[Unknown, Bronze]`, Bronze from the 03-29 event.
  - `test_scd1_only_updates` — CUST00011 phone `08134455667`, 1 version; CUST00002 email `customer.2@hotmail.com` on all versions, 1 version.
  - `test_late_file_split` (YAML scenario `late_file.happy_case`: customer X Silver initially; file B (later) Gold at T2; file A (earlier) Platinum at T1 < T2 with a different phone; apply B then A) → versions `[Silver, Platinum(T1), Gold(T2)]`, phone = file B's (newer), facts created in `[T1, T2)` re-keyed to the Platinum version; equals applying A then B.
  - `test_late_file_extend_backward` (scenario `edge_case_same_as_next`: late event tier equals next version tier) → no new version, next version `valid_from` moved back, facts in window re-keyed, version count unchanged.
  - `test_a_b_a_in_one_version` (scenario `edge_case_a_b_a`: Gold initially; events Silver at T1, Gold at T2) → `[Gold, Silver(T1), Gold(T2)]`.
  - `test_orphan_booking_on_inferred_member` — BKG-10047 `customer_sk` → dim row `customer_id='CUST19999'`, `is_inferred`; `orphan_customer_id` dq business keys for the delta == exactly `{BKG-10047}`; for initial == empty.
  - `test_new_customer_bookings_not_inferred` — BKG-10041..10046 → non-inferred rows of CUST10001..10006.
  - `test_customers_watermark_after_delta` — customers `2024-03-31 18:10:00`.
  - `test_same_timestamp_conflict_quarantined` (scenario `worst_case_same_timestamp`) → dq `tier_conflict_same_timestamp`, no version change.
  - `test_inferred_member_upgraded` — after a scenario batch delivering CUST19999 with tier Gold → still 1 version, `is_inferred=false`, tier Gold, BKG-10047 `customer_sk` unchanged.
- [ ] **Step 2–4:** FAIL → implement → PASS. **Step 5:** Commit `feat: customer SCD2 split rule with fact re-key`.

### Task 10: Idempotency, replay equivalence, `rebuild`

**Files:** `pipeline.rebuild`; `cli rebuild`; `tests/integration/test_idempotency.py`.

**Interfaces — Produces:** `pipeline.rebuild(connection, config, from_batch_id: str | None = None) -> list[RunSummary]` — drops and rebuilds the mart from raw: initial, then every landed batch in `batch_id` order (from `from_batch_id` when given: restore mart to the state before that batch by rebuilding from initial and replaying earlier batches, then later ones). `pipeline.compute_table_fingerprint(connection, table_name: str, exclude_columns: tuple[str, ...]) -> str` (md5 over ordered rows).

- [ ] **Step 1: Failing tests:**
  - `test_run_twice_identical` — fingerprints of all mart tables (no exclusions) + `meta.dq_issue` (excluding only `created_at`, which is pipeline time on delete+insert) equal after run 1 and run 2 of `2024-04-01`; run 2 counts: `bookings_inserted=0, bookings_updated=0, bookings_skipped_stale=1, bookings_skipped_unchanged=56, late_events=0, facts_rekeyed=0, customers_versions_inserted=0`.
  - `test_audit_columns_unchanged_on_rerun` — `max(updated_at)` of `fact_bookings` equal after run 1 and run 2.
  - `test_replay_equivalence` (parametrized: `in_order`, `reversed`, `two_batches`) — split/reorder the delta rows into temp batch files, apply incrementally; compare against `rebuild` on business keys excluding `customer_sk, created_at, updated_at, batch_id, run ids`; dim_customer compared on `(customer_id, valid_from, valid_to, loyalty_tier)`; facts compared on `(booking_id, resolved customer_id, resolved valid_from)`.
  - `test_rebuild_matches_incremental` — after initial + delta, `rebuild()` gives equal business-key fingerprints.
  - **Vacuity check (manual, record in commit message):** temporarily replace the guarded branch with an unconditional `WHEN MATCHED THEN UPDATE` and confirm `test_run_twice_identical` and `test_audit_columns_unchanged_on_rerun` fail; restore.
- [ ] **Step 2–4:** FAIL → implement → PASS. **Step 5:** Commit `test: idempotency, replay equivalence and rebuild`.

### Task 11: Budgets

**Files:** `tests/integration/test_budgets.py`.
- [ ] **Step 1:** Tests: `test_initial_within_budget` (≤ 30 s, `time.perf_counter`), `test_incremental_within_budget` (≤ 10 s), `test_db_file_size` (≤ 100 MB). Peak RAM ≤ 1 GB measured with `resource.getrusage(RUSAGE_SELF).ru_maxrss` in a subprocess run of `heyrcg initial` (macOS reports bytes).
- [ ] Also: suite budget ≤ 120 s, checked by running `uv run pytest --durations=0` once and recording the total; `test_budgets.py` holds the per-command budgets only (a test cannot time its own suite).
- [ ] **Step 2:** Run → PASS; record measured numbers for README. **Step 3:** Commit `test: performance budgets`.

### Task 12: README, ADRs, Part 4

**Files:** `README.md`, `docs/adr/0001-stack-duckdb-sql-runner.md`, `0002-revenue-basis-as-given.md`, `0003-scd2-split-in-place.md`, `0004-first-valid-from-and-unknown-tier.md`.

- [ ] **Step 1:** README sections in the order of spec §9, every number taken from a real run (`uv run heyrcg initial && uv run heyrcg incremental --batch 2024-04-01`, queries saved in `docs/readme_queries.sql`): staging counts from `meta.dq_issue` grouped by rule; edge-case table (case · rows · what we did) covering all §7 cases incl. BKG-00002 two versions, BKG-00012 stale, BKG-10004/10018 dups, BKG-10047 orphan, BKG-10048–50 late-arriving, CUST00006 chained, CUST00010 no-op + dup, CUST00001 Unknown→Bronze, casing, SCD1 updates, new customers, Perth; idempotency table run 1 vs run 2; R3.6 per-hotel table with causes; assumptions table: each of the 4 open questions + revenue basis + watermark departure + initial-seed assumption, with chosen answer, reason, and March per-hotel number under the alternative (computed by re-running the view with the other config); requirements traceability table filled; Part 4 (Snowflake 500M with the DuckDB benchmark labelled as DuckDB + vendor citations from spec §8; Fabric comparison; GM note ≤ 160 words; AI assistant with semantic layer + RLS keyed on hotel business key); "How AI was used"; "How to add a source".
- [ ] **Step 2:** ADRs, each: context, decision, alternatives, consequences, sources.
- [ ] **Step 3:** Fresh-clone check: `git clone . /tmp/heyrcg-check && cd /tmp/heyrcg-check && uv run heyrcg initial && uv run heyrcg incremental --batch 2024-04-01 && uv run pytest` → all pass.
- [ ] **Step 4:** Commit `docs: README, ADRs and Part 4 answers`.
