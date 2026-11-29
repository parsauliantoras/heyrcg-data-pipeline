# HeyRCG take-home — pipeline design

- Date: 2026-11-28
- Status: approved by owner 2026-11-28; §11 updated with the hiring team's answers (2026-11-28)
- Brief: HeyRCG take-home brief (PDF, not included in this repository)
- Gap report: produced by `/assess` in the design session (summary in §11)

## 1. Intent

Build a working, local data pipeline for the HeyRCG Data Engineer take-home:
staging of three dirty sources, a Kimball mart with an SCD2 customer dimension,
an incremental load of the 2024-04-01 delta, and README answers.

Why it matters: this is a hiring assessment. The graders weigh **Part 3
(incremental load)** most, and the candidate must **walk through every line in a
review**. The brief also says "a documented gap beats a silent workaround".
So the code must be explicit and easy to explain, every decision must be written
down with its evidence, and every edge case must be visible in data
(`dq_issue`) and in the README.

### Goals
- G1. One command builds the initial load; one command applies a delta batch.
- G2. All Part 1–3 requirements met (traceability table in README, §10).
- G3. Idempotency proven by tests, not by claims.
- G4. Every data issue is either repaired, flagged or rejected, and logged with a reason.
- G5. Part 4 answers grounded in vendor docs and our own measured numbers.

### Non-goals
- Orchestrator (Airflow, Dagster), cloud warehouse, CI/CD deployment.
- An engine abstraction layer. The SQL is DuckDB SQL; Part 4 explains the
  Snowflake/Fabric port. (Engineering value "ports and adapters" is applied only
  at real boundaries; the warehouse is not swapped in this project.)
- MySQL (only used during profiling to browse the raw CSVs; not part of the repo).
- Bonus marketing mart (`dim_campaign`, `fact_marketing_daily`) — only after the
  core is done; marketing CSV is landed in raw only.

### Anti-goals (failure even if it "works")
- Silent row loss: any row in raw that is not in staging without a `dq_issue` reason.
- An idempotency test that passes without exercising the merge logic.
- Code the candidate cannot explain (framework magic, generated macros).

## 2. Constraints

- Stack (owner decision): **DuckDB `>=1.4.5,<1.5` (LTS) + plain SQL files + one
  Python runner**, Python 3.12+, managed with `uv`. 2.0.1 exists but its age
  could not be confirmed; LTS chosen.
- Must run locally from a clean clone with only `uv` installed.
- Submission: GitHub repo or zip within 4 days of receipt (≈ 2026-11-30).
- Time zones: source timestamps carry no zone; stored as given (`TIMESTAMP`),
  stated in README.

## 3. Approaches considered

| | Approach | Trade-off | Decision |
|---|---|---|---|
| A | DuckDB + SQL files + Python runner | Every step visible; one-file DB opens in DBeaver; we write our own run order | **Chosen** |
| B | dbt-duckdb | Tests/lineage built in; but snapshots take one picture per run and lose chained changes (CUST00006 Silver→Gold→Platinum in one file), so SCD2 needs custom macros anyway; more to explain | Rejected |
| C | MySQL (existing instance) | Visible in DBeaver now; no `MERGE`, no `QUALIFY`; graders must run a server | Rejected |

Out-of-order customer deltas (§7.4):

| | Approach | Decision |
|---|---|---|
| 1 | Detect, stop, require `rebuild --from` | Rejected: needs a manual command in daily ops |
| 2 | **Split the version in place**, re-key facts inside the window | **Chosen by owner**, after cost check (§8) |

### Spike results (DuckDB 1.4.5 and 2.0.1, identical)
- `MERGE` where 2 source rows match 1 target row: **no error**, one row applied
  silently → every MERGE source must be deduplicated, and a blocking check
  asserts one source row per key.
- `WHEN MATCHED AND <guard>` + `RETURNING merge_action`: works.
- Failure inside `BEGIN`: transaction marked aborted; `ROLLBACK` restores table
  and watermark.
- Chained SCD2 close + insert twice in one transaction on a PK table: works.

Sources: DuckDB MERGE INTO <https://duckdb.org/docs/stable/sql/statements/merge_into>,
DuckDB 1.4 MERGE <https://duckdb.org/docs/1.4/sql/statements/merge_into>,
DuckDB merge/SCD2 guide <https://duckdb.org/docs/lts/guides/sql_features/merge.html>,
dbt-duckdb configs <https://docs.getdbt.com/reference/resource-configs/duckdb-configs>.

## 4. Layout and run flow

```
data/initial/        raw_bookings.csv, raw_customers.csv, raw_pos_transactions.csv, raw_marketing_performance.csv
data/delta/          delta_bookings_2024-04-01.csv, delta_customers_2024-04-01.csv
seeds/               status_map.csv, product_map.csv, payment_method_map.csv, fx_rate.csv, tier_map.csv
sql/00_meta/         watermark, run_log, dq_issue, report_snapshot
sql/10_raw/          land CSVs: all VARCHAR, read by header name (union_by_name), + batch_id, source_file, source_row_no, loaded_at
sql/20_staging/      typed, cleaned, deduplicated; writes dq_issue
sql/30_mart/         dims + facts (initial build), report views
sql/40_incremental/  customer SCD2 (split rule), fact MERGEs, watermark advance
sql/90_checks/       blocking checks
heyrcg/              cli.py, runner.py (runs SQL files in order with params), config.py (business rules)
tests/               pytest
docs/specs/, docs/adr/, README.md, pyproject.toml
warehouse/heyrcg.duckdb   (git-ignored)
```

The 6 CSVs move from the project root into `data/` (owner approved).

Commands:
- `uv run heyrcg initial` — reset DB; create meta; land initial CSVs
  (`batch_id='initial'`); stage; build mart; seed watermark per source
  = `2024-03-28 00:00:00`; save `report_snapshot('after_initial')`.
- `uv run heyrcg incremental --batch 2024-04-01` — one transaction, §7.
- `uv run heyrcg rebuild [--from <batch_id>]` — rebuild the mart by replaying raw
  batches in order through the same SQL. For logic fixes (backfill), because the
  `updated_at` guard blocks in-place fixes when the timestamp did not change.
- `uv run heyrcg check` — run blocking checks; non-zero exit on failure.

Raw layer: append-only across batches, replaced within a batch. `run_log`
stores a SHA-256 checksum per landed file. Re-running a batch whose files have
the **same checksum** processes it again (idempotent; run 2 goes through the
MERGE and changes nothing) — this is the "safe re-run after failure or resend"
path. If an already-applied batch arrives with **different content**,
`incremental` refuses (exit code 2) and points to `rebuild --from <batch_id>`,
because rows removed from a corrected file would otherwise stay in the mart.

Staging runs **one batch at a time** (input = that batch's raw rows).
Deduplication happens inside the batch; between batches the MERGE guard
(`updated_at`, `row_hash`) decides. `rebuild` replays batches one by one.

Extension point: a new source = a new CSV name pattern
(`delta_<entity>_<YYYY-MM-DD>.csv`) + one staging SQL file + one entry in the
runner's source registry. README has a "how to add a source" note.

## 5. Staging (Part 1)

Principle: **flag, don't drop.** Reject only when the business key is broken
(missing key, key date unparsable). Every action writes
`dq_issue(batch_id, source_table, source_row_no, business_key, rule_code, action, detail)`,
`action ∈ {repaired, flagged, rejected, deduplicated, skipped}` (`rejected` = kept out of staging;
`skipped` = staged, but its change is not applied: stale update, same-timestamp tier conflict). `dq_issue` is replaced
per batch (delete + insert), so re-runs do not grow it.
Reconciliation test per table and batch: raw rows = staged + rejected + deduplicated.

Delta files go through **the same staging SQL** (deltas are untrusted).

Naming: snake_case; suffixes `_id`, `_date`, `_at`, `_amount`, `_percentage`,
`num_` for counts (FitHub SQL standard).

Value mappings are seed CSVs; an unmapped spelling → `unknown` + `dq_issue`.

### Bookings
- Dedup key `booking_id` (within the batch); survivor = latest `updated_at`
  (nulls last), then highest `source_row_no`. Removed rows logged `deduplicated`.
- Status: 21 spellings → `confirmed, checked_in, checked_out, cancelled, no_show`.
  `completed → checked_out` (assumption).
- Booleans: `lower(trim())`; `1/true/yes → TRUE`, `0/false/no → FALSE`, blank → NULL.
- **Check-out before check-in (122 rows):** `nights` and revenue agree, dates do
  not. Measured: trusting check-in fits all 122 (≥ `created_at`, inside Q1); the
  other reading breaks 4 vs `created_at` and moves 10 out of Q1.
  → `check_out_date = check_in_date + num_nights`, original kept in
  `source_check_out_date`, action `repaired`.
- Revenue columns (decision: default = **as given by source**):
  - `source_revenue_idr_amount` — as given.
  - `gross_room_revenue_idr_amount` = rate × nights × FX (`seeds/fx_rate.csv`:
    `currency, effective_from, rate`; lookup = latest `effective_from` ≤ the
    batch's extract date, so test batches with new ids still resolve).
    Measured rates: from 2024-03-28 USD 15,800 / SGD 11,700 / AUD 10,200;
    from 2024-04-01 AUD 10,400 (USD/SGD unchanged). FX is a seed because the
    delta mixes discounted and undiscounted rows, so an implied FX from the
    batch is wrong.
  - `net_room_revenue_idr_amount` = gross × (1 − discount).
  - `revenue_idr_amount` = source value; when null, filled per
    `config.revenue_fill_basis` (default `gross`, the raw method),
    `is_revenue_imputed = TRUE`. Never imputed for cancelled / no_show.
  - (superseded, see §6.1) `recognised_revenue_idr_amount` = `revenue_idr_amount` if status ∈
    `config.revenue_statuses` (default `confirmed, checked_in, checked_out`), else 0.
- Unparsable `nights` or amount → NULL + `flagged`.
- 2 suspected duplicate bookings (same customer/hotel/dates, different ids:
  BKG-00879/03055, BKG-01747/03126): kept, `flagged`.
- `orphan_customer_id` flag (BKG-10047 → CUST19999); row kept.
- Booking-level name/email stay in staging only.

### Customers
- Email `lower(trim())`; invalid → `flagged`, not repaired.
- Tier via `seeds/tier_map.csv` → `{Bronze, Silver, Gold, Platinum}`; blank → `Unknown`.
- Dedup key `customer_id` (within the batch) for SCD1 attributes; survivor =
  latest `updated_at` (nulls last), valid email, most non-null fields, highest
  `source_row_no`. Tier events are not collapsed here: all distinct tier events
  of the batch go to the SCD2 step (§7.4), so chained changes are kept.

### POS
- Dedup key `pos_transaction_id`; exact duplicates (340) `deduplicated`;
  differing duplicates keep last + `flagged`.
- Dates by pattern: ISO, `YYYYMMDD`, `DD Mon YYYY`, `-` = month-first,
  `/` = day-first (proven: no `-` row has first field > 12, 1,547 have second > 12;
  mirror for `/`). Unparsable → `rejected`.
- `total_amount`: strip `IDR`, spaces, commas → `DECIMAL(18,2)`.
- Blank `unit_price` = total / quantity (`repaired`).
- Blank `hotel_name` from an outlet → hotel map built from rows where both are
  present (14 outlets, 1:1); conflicts `flagged`.
- 30 item spellings → 15 products (`product_map`); category from product; source
  category kept, disagreement `flagged`.
- `is_after_extract` = transaction date ≥ 2024-03-28 (the extract ran at
  03-28 00:00, so a date of 03-28 is after it; consistent with "date read as
  midnight" in §6). Count measured in the build (424 rows are dated 03-29 to
  03-31; rows dated 03-28 come on top). Kept in the
  fact; report views exclude them by default (`config.include_after_extract_pos = False`);
  README shows the excluded count and IDR total.

## 6. Mart (Part 2)

### dim_customer (SCD2 on loyalty_tier)
Columns: `customer_sk` (sequence), `customer_id`, `loyalty_tier`, SCD1 attributes,
`valid_from` (TIMESTAMP), `valid_to` (exclusive; `9999-12-31` current),
`is_current`, `version_no`, `is_inferred`, `source_updated_at`, audit.
- **SCD1:** name, email, phone, city, nationality, joined_date — overwritten on
  every version of the customer. They are corrections or contact data; no report
  needs their history.
- **First version of every customer starts `1900-01-01`**, whichever file it
  comes from: raw has no effective dates, and 29 bookings were created before
  the customer's `joined_date`; delta-new customers CUST10001–6 have bookings
  created 03-28 but `updated_at` 03-29.
- **Unknown tier is a value.** Change test `IS DISTINCT FROM` on the cleaned tier.
  Blank → Bronze (CUST00001) opens a new version (owner decision): history shows
  only what we knew and when.
- Unknown member `customer_sk = -1` (POS without customer).
- Inferred member for orphan business keys (CUST19999): `is_inferred = TRUE`,
  attributes Unknown. When the real record arrives: overwrite all attributes in
  place incl. tier, `is_inferred = FALSE`, keep `valid_from = 1900-01-01`, no new version.

### dim_hotel
`hotel_sk`, `hotel_id` (business key = normalised name slug), `hotel_name`; 6 hotels
+ `-1`. SCD1. Outlet stays in the POS fact as a column.

### dim_date
`date_key` (YYYYMMDD), calendar fields. Range **2020-01-01 to 2030-12-31**: wider
than the brief's Q1–Q2 because `created_at` starts 2023-10-04 and later deltas
carry future stays; a narrower range made out-of-range dates fall back to `-1`
and failed the report snapshot (final review). `-1` = unknown.

### dim_product (small bonus)
15 products + category, from `product_map`.

### fact_bookings — one row per `booking_id` (MERGE key)
- `customer_sk` = version valid at booking `created_at` (`valid_from <= created_at < valid_to`;
  date read as midnight; same-day-as-change bookings stay on the old version —
  stated limit, no existing booking affected). Re-keyed **only** inside a split
  window (§7.4).
- `hotel_sk`, `check_in_date_key`, `check_out_date_key`, `created_date_key`.
- room_type, channel, booking_source, booking_status, currency_code, is_loyalty_member.
- num_nights, rate_per_night_amount, discount_percentage, fx_rate, the 5 revenue
  columns, `is_revenue_imputed`, `row_hash`, `source_updated_at`, `batch_id`, audit.
- Physically ordered by `created_date` (§8).

### fact_pos_transactions — one row per `pos_transaction_id`
`customer_sk` (version valid on transaction date, or -1), `hotel_sk`,
`transaction_date_key`, `product_sk`, outlet_name, payment_method, quantity,
unit_price_amount, total_amount_idr, `is_after_extract`, `row_hash`, `batch_id`,
audit. Physically ordered by transaction date.

### 6.1 Stakeholder-facing mart (owner decision, 2026-11-29)
The mart holds only keys, business columns, data-quality flags and `created_at` / `updated_at`, each with a
`COMMENT ON COLUMN` description. Source values stay in `raw` / `stg`. Pipeline-control columns move to sidecar tables:
`meta.fact_bookings_load_state` (`booking_as_of_at`, `source_updated_at`, `row_hash`, stored source total, discount,
`is_discount_in_source_total`, `batch_id`), `meta.fact_pos_load_state` (`row_hash`, `batch_id`) and
`meta.customer_load_state` (`scd1_source_updated_at`, the SCD1 guard). `batch_id` is dropped from the dimensions.
Revenue columns in `fact_bookings`: `booking_value_idr_amount` (after discount, cancelled included) and
`revenue_idr_amount` (final: booking value for revenue statuses, 0 for cancelled / no-show). Earlier mentions of
`row_hash`, `source_updated_at`, `batch_id` or `recognised_revenue_idr_amount` on mart tables in §6–§7 refer to these
homes now.

### Null strategy
- Foreign keys never NULL: `-1` (unknown) or an inferred member.
- Dimension descriptive attributes: `'Unknown'`.
- **Measures stay NULL when unknown, never 0.** Exception:
  `recognised_revenue_idr_amount` is defined 0 for non-revenue statuses.
- Every imputed value has an `is_*_imputed` flag.
- Booleans: NULL = unknown.

### Audit
`created_at`, `updated_at` (pipeline time) and `batch_id` on every table. Updates
happen only when `row_hash` differs, so a re-run leaves audit columns unchanged.

### Report views
- `rpt_monthly_revenue_by_hotel`: month by check-in date (default;
  `config.revenue_month_basis = 'check_in' | 'stay_night'`). Columns: room
  revenue (`recognised_revenue`), F&B revenue (`fact_pos_transactions`, by
  transaction month), total. The brief does not say rooms only.
- `rpt_fnb_revenue_per_guest`: per hotel and month, revenue of lines with a known
  customer ÷ `COUNT(DISTINCT customer_id)`; unattributed revenue shown as its own
  column; option `per_staying_guest` (guests with a stay that month).

## 7. Incremental load (Part 3)

### 7.1 Order — one transaction per batch
1. If `run_log` shows the batch already applied with a different file checksum →
   refuse, exit code 2 (→ `rebuild --from`). Same checksum → continue (re-run).
2. Land delta files to raw (`batch_id = 2024-04-01`).
3. Stage with the same staging SQL.
4. Customers (§7.4).
5. Inferred members for orphan bookings in the batch.
6. `fact_bookings` MERGE (§7.3).
7. Fact re-keys for splits (§7.4).
8. Blocking checks (§7.6). Any failure → `ROLLBACK`; watermark unchanged.
9. Watermarks advance; `run_log` row; `report_snapshot('after_<batch>')`.

### 7.2 Watermark
- Table `meta.watermark(source, watermark_at, updated_at)`; seed `2024-03-28 00:00:00`
  for bookings, customers, pos.
- After a batch: `GREATEST(old, MAX(updated_at) of applied rows)`; never moves back.
  Expected after 2024-04-01: bookings `2024-03-31 20:57:00`, customers
  `2024-03-31 18:10:00`, pos unchanged (no delta, no `updated_at`).
- The watermark **never accepts or rejects a row**; each row is decided against
  the mart. Its job: extract boundary for the next pull
  (`updated_at > watermark − config.extract_lookback`, default 1 day, safe because
  merges are idempotent) and monitoring.
- **Assumption:** initial rows count as `source_updated_at = 2024-03-28 00:00:00`
  (brief's watermark start; raw files have no `updated_at`). Under another reading
  BKG-00012 (03-20) and CUST00010's Gold row (03-28 08:00) would be decided
  differently; README lists them.

### 7.3 fact_bookings MERGE
- Source: staged batch deduplicated by `booking_id`, dimension keys resolved,
  `row_hash` computed. Blocking check: one source row per key.
- `WHEN MATCHED AND src.source_updated_at > tgt.source_updated_at AND src.row_hash IS DISTINCT FROM tgt.row_hash THEN UPDATE`
- `WHEN NOT MATCHED THEN INSERT`
- Rows not newer than target and with a different hash → `dq_issue stale_update`
  (BKG-00012). Same timestamp and same hash → silent replay, no `dq_issue`.
- A newer row with the same hash only moves `source_updated_at` forward (outcome `refreshed`), so an older row
  arriving later is stale instead of overwriting it (final review).
- `RETURNING merge_action` → `stg.merge_actions` → counts into `run_log`; blocking check 07 compares them with
  the planned outcomes (verifier).
- Out-of-order booking files are safe by this per-row rule.

### 7.4 Customer SCD2 — one split rule
Input per customer: existing versions + batch events (exact duplicates dropped,
tier cleaned, sorted by `updated_at`; same timestamp with different tiers →
quarantine). For each event at time *t*, find version V covering *t*:
- Same tier as V → no-op (replay or no-change row; CUST00010's 03-28 Gold).
- Different tier, and the next version W has the same tier as the event →
  **extend W backward** (`W.valid_from = t`, `V.valid_to = t`). No version is deleted.
- Otherwise → `V.valid_to = t`; insert V' `[t, old V.valid_to)` with the event tier.
  If V was current this is the normal close + open.
- Re-key facts of that customer whose as-of date is in `[t, old V.valid_to)`
  from V's sk to the new/extended sk — `fact_bookings` by created date,
  `fact_pos_transactions` by transaction date. All re-keys of a run in one
  UPDATE per fact, always with the date-window predicate (pruning).
- SCD1 attributes from the latest event, written to all versions — **only if**
  that event's `updated_at` is later than the customer's stored
  `source_updated_at` (so a late file never writes older phone/email over newer).
- New customers: first version `1900-01-01` with their first tier; later events
  in the same batch split from there.
- Expected for 2024-04-01, every delta customer (15 distinct, 18 rows):

  | Customer | Outcome |
  |---|---|
  | CUST00001 | split: Unknown → Bronze (03-29) |
  | CUST00002 | SCD1 only: email fixed, no new version |
  | CUST00006 | 2 splits: Silver → Gold (03-30 10:30) → Platinum (03-31 18:10) |
  | CUST00010 | 1 split: Gold → Platinum (03-31 11:30); 03-28 Gold row no-op; 1 exact duplicate dropped |
  | CUST00011 | SCD1 only: phone filled, no new version |
  | CUST00012 | split: Silver → Gold ("gold") |
  | CUST00016 | split: Bronze → Silver |
  | CUST00020 | split: Bronze → Silver ("SILVER") |
  | CUST00024 | split: Gold → Platinum |
  | CUST10001–06 | new: 1 version each, from 1900-01-01 |

  Asserted counts: 7 existing versions closed (CUST00006's Silver row is closed
  once; its Gold version is inserted already closed), 8 split versions inserted, 6 new-customer
  rows inserted, 2 SCD1-only updates, 1 no-op, 1 exact duplicate dropped.
- `run_log` records late events and re-keyed rows per run.

### 7.5 Idempotency and correctness tests
- **Exact run-1 counts (2024-04-01):** bookings 57 distinct staged, 50 INSERT,
  6 UPDATE (BKG-00002, 00003, 00006, 00010, 00011, 00013), 1 stale (BKG-00012),
  3 rows deduplicated (BKG-10004, BKG-10018 exact copies; the earlier BKG-00002
  row of 03-28 15:00); customer version counts as in §7.4;
  watermarks as in §7.2.
- **Run twice:** hash of every mart table and `dq_issue` (all columns, keys
  included) equal after run 1 and run 2; run 2 `run_log` shows 0 merge actions,
  0 late events, 0 re-keys.
- **Replay equivalence:** incremental result equals a full rebuild from all
  events, for delta delivered in order, reversed, and split into 2 batches.
  Compared on business keys (+ `valid_from` for dim_customer, + the resolved
  `customer_id`/`valid_from` behind each fact `customer_sk`), excluding surrogate
  key values and pipeline audit times, which legitimately differ.
- **Late file:** split the delta into an earlier and a later file, apply later
  first; result equals in-order. Fixture includes an SCD1 field that differs
  between the two files.
- **Two versions of one booking in one file** (BKG-00002): own test; the 03-29
  `cnx` row wins.

### 7.6 Checks
- **Blocking (roll back the batch):** PK unique in every mart table; one MERGE
  source row per key; every fact FK resolves to a dimension row (no orphan
  `customer_sk`); inserted + updated + skipped_stale + skipped_unchanged = staged
  distinct count (run 1: 50 + 6 + 1 + 0 = 57; run 2: 0 + 0 + 1 + 56 = 57); SCD2 no
  overlapping periods and exactly one `is_current` per customer; accepted values
  on `loyalty_tier`.
- **Quarantine (row level):** contract failures → `dq_issue`, row left out of the
  MERGE (broken key, unparsable key date, same-timestamp tier conflict).

### 7.7 R3.6 answer
`report_snapshot` stores March revenue by hotel after initial and after the batch;
README explains the difference per hotel and per cause (cancellation, extension,
late-arriving bookings). Assessor's illustrative numbers (check-in month,
latest-wins): Alaya Ubud +7.26M (BKG-00010 extended), Bisma Eight −18.95M
(BKG-00002 cancelled −26.15M, late BKG-10049 +7.20M), The Mulia Nusa Dua +35.36M
(late BKG-10048, 10050), others 0. The build must reproduce or explain any difference.

## 8. Scale and performance

### Cost of split in place (owner asked to verify)
Benchmark — **DuckDB 1.4.5 native storage** (20M bookings over 5 years, 163 row
groups of 122,880 rows; 1-day late windows):

| Late events / run | Rows re-keyed | Row groups touched, sorted by created date | Random order |
|---|---|---|---|
| 10 | 10 | 1 (0.6%) | 10 (6%) |
| 100 | 100 | 1–4 (≤2.5%) | 74–78 (~47%) |
| 1,000 | ~1,000 | 1–4 (≤2.5%) | 162–163 (~100%) |

Vendor behaviour (not measured by us): Snowflake micro-partitions are immutable;
an UPDATE writes new micro-partitions, and scattered changes rewrite every row
of each touched partition; pruning uses partition min/max metadata
(<https://docs.snowflake.com/en/user-guide/tables-clustering-micropartitions>,
<https://www.snowflake.com/en/blog/engineering/adaptive-warehouses-dml-performance/>).
Fabric **Lakehouse (Delta)** with deletion vectors marks changed rows instead of
rewriting files at once; OPTIMIZE / REORG rewrites later
(<https://learn.microsoft.com/en-us/fabric/data-engineering/delta-lake-deletion-vectors>,
<https://learn.microsoft.com/en-au/fabric/data-engineering/delta-optimization-and-v-order>).

Conditions that keep split in place cheap: facts clustered on the as-of date;
re-key predicate always includes the date window; one UPDATE per run; on Fabric
deletion vectors + scheduled OPTIMIZE. Trade-off: clustering `fact_bookings` by
check-in instead widens the window by the booking lead time (up to 90 days).

### Budgets (local, Apple Silicon laptop; enforced by a pytest timing test)
| Run | Data | Budget |
|---|---|---|
| `initial` | ~17.7k raw rows | ≤ 30 s wall, ≤ 1 GB RAM |
| `incremental` | 78 delta rows | ≤ 10 s wall |
| full test suite | — | ≤ 120 s |
| DuckDB file | — | ≤ 100 MB |
100× (Part 4 discussion, not built): 320k bookings, 1.2M POS — still a laptop
workload for DuckDB; the 500M Snowflake case is answered in Part 4.

## 9. README and docs (Part 4 included)

README order: run (3 commands) · architecture diagram · staging decisions with
counts · model + SCD1/SCD2 choices · null strategy · incremental flow · edge-case
table (case · rows · what we did) · idempotency proof (run 1 vs run 2) · R3.6 ·
assumptions: for each open stakeholder question, the chosen answer, why, and the
March per-hotel number under the other answer · requirements traceability
(requirement · file · test · status) · Part 4 · how AI was used.

Part 4:
- Snowflake, 500M `fact_bookings`: cluster on created date (benchmark labelled
  DuckDB + vendor docs); MERGE with date-range predicate for pruning; warehouse
  sizing + resource monitors and auto-suspend for predictable cost; short Fabric
  comparison (Lakehouse Delta vs Warehouse, shared capacity).
- GM note (~150 words, plain English): the cancellation-zero-out effect on March
  revenue, with numbers from the build.
- AI assistant: semantic layer with fixed metric definitions; row-level security
  via an entitlement table keyed on the **hotel business key**, resolved to
  `hotel_sk` at query time.

ADRs (`docs/adr/`): 0001 stack; 0002 revenue basis (as given by source);
0003 SCD2 split in place; 0004 first `valid_from` = 1900-01-01 and Unknown tier
as a value; 0005 revenue from source totals after discount, no inferred FX (supersedes 0002).

## 10. Requirement traceability (to be filled by the build)

| Req | Where | Test |
|---|---|---|
| R1.1–R1.5 staging | `sql/20_staging/` | reconciliation, mapping tests |
| R2.1 SCD2 + SCD1 | `sql/30_mart/dim_customer.sql`, `sql/40_incremental/` | SCD2 tests |
| R2.2–R2.5 dims/facts | `sql/30_mart/` | grain/PK checks |
| R2.6 SK + as-of join | facts | FK + as-of tests |
| R2.7 audit | all tables | audit-unchanged-on-rerun test |
| R2.8 nulls | §6 | null tests |
| R2.9 questions | report views | report tests |
| R3.1 watermark | `meta.watermark` — **departs from the brief's "only process rows newer than the watermark" (owner decision)**: every row in a delivered file is compared with the mart so late files apply without manual steps; README explains why and shows BKG-00012 rejected as `stale_update` | watermark test |
| R3.2 MERGE | `sql/40_incremental/` | exact counts |
| R3.3 SCD2 incremental | split rule | version tests |
| R3.4 idempotency | — | run-twice + replay tests |
| R3.5 edge cases | README table | per-case tests |
| R3.6 March change | `report_snapshot` | snapshot diff test |
| R3.7 untrusted delta | same staging SQL | delta staging test |
| R4.1–R4.3 | README | — |

## 11. Business rules — answered by the hiring team (2026-11-28)

1. Revenue after discount; the raw file's undiscounted totals are a source bug → `revenue_basis = net`. Owner
   decision: no inferred FX. Revenue = source total `TotalRevenue_IDR`, × (1 − discount) when the discount is not in it
   yet, decided per row (`is_discount_in_source_total`: raw → no; delta → yes, unless resent with the same total and
   discount, then the stored basis). Missing totals: IDR computed as rate × nights × (1 − discount); non-IDR left NULL
   and flagged `revenue_missing_no_fx` (38). FX seed removed. Supersedes ADR 0002's earlier default.
2. Revenue split across each night of the stay; cancelled and no-show count as zero → `revenue_month_basis = stay_night`.
3. F&B per guest = all F&B revenue (with or without customer id) ÷ distinct customers with a stay at that hotel in the
   month → `fnb_guest_basis = staying_guest`.
4. POS rows dated on/after the extract are kept and noted → `include_after_extract_pos = True`.

R3.6 under these rules (March, net, per night): Alaya Ubud +7,264,738.00; Bisma Eight −18,164,025.60;
The Mulia Nusa Dua +35,360,000.00; others 0 — matched to the cent by an independent calculation from the CSVs.

## 12. Left to the builder
- Exact SQL shape (CTEs per the FitHub SQL standard; MySQL not involved).
- Python module internals (follow python-dev-standards).
- Seed CSV contents (from the profile counts in the gap report).
- Test fixture design.
