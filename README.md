# HeyRCG take-home — staging, Kimball mart and incremental load

A local pipeline on **DuckDB**: plain SQL files, run in order by a small Python runner. It stages three dirty
sources, builds a Kimball mart with an SCD2 customer dimension, and applies the 2024-04-01 delta incrementally
and idempotently. Every repair or skipped row is logged with a reason in `meta.dq_issue`.

Design spec: [`docs/specs/2026-11-28-heyrcg-pipeline-design.md`](docs/specs/2026-11-28-heyrcg-pipeline-design.md) ·
decisions: [`docs/adr/`](docs/adr/) · plan: [`docs/plans/`](docs/plans/).

## 1. Run it

Needs only [`uv`](https://docs.astral.sh/uv/) (it installs Python 3.12+ and DuckDB 1.4 LTS).

```bash
uv run heyrcg initial                          # reset warehouse, load the initial files (data/initial/)
uv run heyrcg incremental --batch 2024-04-01   # apply data/delta/delta_*_2024-04-01.csv
uv run pytest                                  # 131 tests, about 20 s
```

Other commands: `uv run heyrcg check` (blocking data checks), `uv run heyrcg rebuild [--from <batch>]`
(rebuild staging and mart from raw by replaying every batch). The warehouse is `warehouse/heyrcg.duckdb`; it opens
in DBeaver (DuckDB driver). Report views read their settings from `meta.report_config`, so they work in any session.

| Command | Measured (Apple Silicon laptop) | Budget |
|---|---|---|
| `initial` | 0.48 s, peak RSS 196 MB | 30 s, 1 GB |
| `incremental` | 0.09 s | 10 s |
| DuckDB file after both | 23.9 MB | 100 MB |
| full test suite | 17 s | 120 s |

## 2. Architecture

```
data/initial/*.csv ─┐                      ┌─ meta.watermark, run_log, landed_file (checksums), dq_issue, report_snapshot
data/delta/*.csv  ──┼─► raw.*  ──► stg.* ──┼─► mart.dim_customer (SCD2) · dim_hotel · dim_date · dim_product
                    │   all VARCHAR,  per   │   mart.fact_bookings · fact_pos_transactions
                    │   by header,    batch │   mart.rpt_monthly_revenue_by_hotel · rpt_fnb_revenue_per_guest
                    │   + lineage     typed,└─► sql/90_checks (blocking; roll back the batch on failure)
                    │                 cleaned,
                    │                 deduplicated
sql/00_meta  10_raw  20_staging  30_mart  40_incremental  50_reports  90_checks      heyrcg/ (cli, pipeline, landing, runner, checks, config)
```

- **raw**: every column as text, under its source header name, plus `batch_id`, `source_file`, `source_row_no`,
  `loaded_at`. Append-only across batches; replaced within a batch. `meta.landed_file` keeps a SHA-256 per file.
- **stg**: one batch at a time. The delta files go through **the same staging SQL** as the initial load (the brief
  says deltas are untrusted).
- **mart**: Kimball star. Facts use surrogate keys; `-1` is the unknown member in every dimension.
- **Business rules** confirmed by the hiring team (revenue after discount, split per night, F&B per staying guest,
  POS rows after the extract kept) are settings in `heyrcg/config.py` (§9).

## 3. Part 1 — staging decisions

Principle: **flag, don't drop.** A row leaves staging only when its business key is broken (missing id, or a key
date that cannot be parsed). Every action is a row in `meta.dq_issue` (`repaired`, `flagged`, `deduplicated`,
`rejected` = kept out of staging, `skipped` = staged but its change not applied). `meta.v_batch_reconciliation`
proves raw = staged + rejected + deduplicated for each batch and source (tested).

Naming: snake_case, suffixes `_id`, `_date`, `_at`, `_amount`, `_percentage`, `num_`. Dates are `DATE`
(YYYY-MM-DD); timestamps have no time zone in the source and are stored as given.

| Source | Rule | Rows (initial) | What we did |
|---|---|---|---|
| bookings | 18 status spellings (after lower/trim) | 3,200 | `seeds/status_map.csv` → confirmed 1,536 · checked_in 655 · checked_out 391 · cancelled 505 · no_show 113. "completed" → checked_out (assumption) |
| bookings | `is_loyalty_member` = 1/true/yes, 0/false/no, blank | 458 blank | TRUE / FALSE / NULL. Kept on the booking: it disagrees across one customer's bookings for 534 of 783 customers, so it is not a customer attribute |
| bookings | check-out 1–3 days **before** check-in | 122 | `nights` and revenue agree with each other, the dates do not. Trusting check-in fits all 122 (on/after `created_at`, inside Q1); the other reading breaks 4 and moves 10 out of Q1. → `check_out_date = check_in_date + nights`, original kept in `source_check_out_date` (`repaired`) |
| bookings | revenue ignores `discount_pct` in the raw file (a source bug, confirmed by the hiring team) | 2,416 lowered | revenue = `TotalRevenue_IDR` × (1 − discount) when the discount is not in the total yet. **No FX is used**: the total is already in IDR. Measured on IDR rows (where no FX is needed): the raw file never includes the discount (1,475 of 1,475), new delta bookings always do, and a resent booking with the same total and discount carries the old raw value. The rule is stored per row as `is_discount_in_source_total` (see §5) |
| bookings | `TotalRevenue_IDR` blank | 140 | 71 IDR bookings computed as rate × nights × (1 − discount) — no FX needed (`repaired`, `is_revenue_imputed`). **38 non-IDR bookings stay NULL** (`revenue_missing_no_fx`, `flagged`): without an official FX table we do not guess a rate, so monthly revenue leaves them out (17 of them start between 20 Feb and 31 Mar). The other 31 are cancelled / no-show and stay NULL |
| bookings | same customer, hotel and dates, different id | 4 | kept, `flagged` (BKG-00879/03055, BKG-01747/03126) |
| bookings | dedup key `booking_id` | 0 (initial) / 3 (delta) | latest `updated_at`, then last row in the file |
| customers | dedup key `customer_id` | 50 | 50 ids appear twice (18 identical, 32 differ only in email; none differ in tier). Survivor: latest `updated_at`, valid email, most filled fields, last row |
| customers | email | 199 | lower/trim; invalid format `flagged`, not repaired |
| customers | tier blank | — | stored as `Unknown` (a value; see §4) |
| POS | dedup key `pos_transaction_id` | 340 | all 340 pairs are exact copies |
| POS | 5 date formats | 12,059 | parsed by pattern. `-` is **month-first** (no row has first field > 12; 1,547 have second field > 12), `/` is **day-first** (mirror image). All rows parse into 2024-01-01..2024-03-31 |
| POS | `total_amount` like `IDR 220,000`, float noise | 1,851 | strip `IDR`, spaces, commas → `DECIMAL(18,2)` |
| POS | `unit_price` blank | 451 | total ÷ quantity (`repaired`) |
| POS | `hotel_name` blank | 575 | from outlet → hotel map built from the data (14 outlets, each maps to one hotel) |
| POS | item spellings | 23 (lower/trim) | → 15 products (`seeds/product_map.csv`), category from product |
| POS | dated on/after the 28 Mar extract | 579 (127.1M IDR) | kept and counted in the reports (hiring team, §9); flagged `is_after_extract` so they can be filtered |

## 4. Part 2 — the mart

- **`dim_customer`, SCD2 on `loyalty_tier`.** `valid_from` / `valid_to` (exclusive; `9999-12-31` = current),
  `is_current`, `version_no`, `is_inferred`.
  - **SCD1 (overwrite on every version):** name, email, phone, city, nationality, joined_date. They are
    corrections or contact data; no report needs their history, and keeping old emails or phone numbers has no value.
  - **First version of every customer starts 1900-01-01**, whichever file it comes from. Raw has no effective dates,
    and 29 bookings were created before the customer's `joined_date`; the new customers CUST10001–06 have bookings
    created on 03-28 but `updated_at` on 03-29.
  - **`Unknown` tier is a value.** Blank → Bronze (CUST00001) opens a new version: history shows only what we knew and when.
  - **Inferred member** for a customer id used by a fact but absent from every customer file (CUST19999). When the real
    record arrives, it fills that row in place (no new version), so facts keep their key.
- **`dim_hotel`** (6 hotels, `hotel_id` = slug of the name, so a new hotel in a delta still gets a key),
  **`dim_date`** (2020-01-01..2030-12-31: wider than Q1–Q2 because `created_at` starts in Oct 2023 and later deltas
  carry future stays, so a valid date never falls back to `-1`), **`dim_product`** (15, small bonus).
- **`fact_bookings`**: one row per `booking_id`. `customer_sk` = **the version valid at booking `created_at`**.
  Two money columns: `booking_value_idr_amount` (value of the booking after discount, cancelled included) and
  **`revenue_idr_amount`** (the final room revenue: booking value for confirmed / checked-in / checked-out, 0 for
  cancelled and no-show — the one reports use). Physically ordered by created date (see §10).
- **`fact_pos_transactions`**: one row per POS line; `customer_sk` = version valid on the transaction date, `-1` when no customer.
- **The mart is stakeholder-facing:** only keys, business columns, data-quality flags (`is_revenue_imputed`,
  `is_checkout_repaired`, …) and `created_at` / `updated_at`. Every column has a description (`COMMENT ON COLUMN`, shown
  in DBeaver). Source values stay in `raw` and `stg`; pipeline-control columns (`source_updated_at`, `row_hash`, the
  re-key date, the stored source total and discount basis, `batch_id`) live in `meta.fact_bookings_load_state`,
  `meta.fact_pos_load_state` and `meta.customer_load_state`.
- **Audit**: `created_at` and `updated_at` (pipeline time) on every table. Rows are updated only when their content hash
  changes, so a rerun leaves audit columns alone (tested).

**Null strategy.** Foreign keys are never NULL (`-1` or an inferred member). Dimension text attributes use `'Unknown'`
(set at the customer staging output, so the SCD1 change test compares like with like).
**Measures stay NULL when unknown, never 0** — the one exception is `revenue_idr_amount`, which is defined as 0 for
cancelled and no-show bookings. Every imputed value has an `is_*_imputed` flag. Boolean NULL means unknown.

**The two questions:** `mart.rpt_monthly_revenue_by_hotel` (room, F&B and total revenue per hotel and month) and
`mart.rpt_fnb_revenue_per_guest`. Room revenue is split across the nights of the stay; F&B per guest = all F&B revenue
(with or without a customer id) ÷ distinct customers with a stay at that hotel in the month. March 2024 after the delta:
room 10,632.4M IDR, F&B 894.5M IDR (all 6 hotels; 38 non-IDR bookings without a source total are not included).

## 5. Part 3 — incremental load

One transaction per batch (`heyrcg incremental --batch 2024-04-01`):

1. If this batch was applied before **with different file content** (checksum) → refuse, exit code 2, point to
   `rebuild --from`. Same content → run again (safe resend).
2. Land the delta files into raw, then stage them with the same SQL as the initial load.
3. **Customers (SCD2), one split rule** (`sql/40_incremental/02_customer_scd2.sql`). For each tier event at time *t*,
   find the version V that covers *t*. Same tier as before → no-op. Different tier → V ends at *t*, a new version
   starts at *t*. If the new version would have the same tier as the next version W, W is extended back instead.
   No version is ever deleted. When V is the current version this is the normal close-and-open; when V is a closed
   version it is a late file. SCD1 attributes are written only when the row is newer than what is stored.
4. Inferred members for orphan customer ids.
5. **`fact_bookings` MERGE** on `booking_id`: update only when the source is **newer** and its **content differs**;
   insert new ids. The decision reads `meta.fact_bookings_load_state`. A newer row with the same content only moves the
   stored `source_updated_at` forward, so an older row that
   arrives later cannot overwrite it. Each staged booking gets one planned outcome (inserted / updated / refreshed /
   skipped_stale / skipped_unchanged); the MERGE's own `RETURNING merge_action` is stored in `stg.merge_actions`, and a
   blocking check fails the batch if what the MERGE did differs from the plan.
6. **Re-key** facts inside each new SCD2 window (bookings by created date, POS by transaction date).
7. Report snapshot, **blocking checks** (any failure rolls back everything, watermark included), then the watermark moves.

**Watermark.** `meta.watermark(source, watermark_at)`, seeded at `2024-03-28 00:00:00` for bookings, customers and
pos_transactions. After a batch it becomes `GREATEST(old, latest applied updated_at)` and never moves back: after
2024-04-01, bookings `2024-03-31 20:57:00`, customers `2024-03-31 18:10:00`, POS unchanged (no POS delta, no `updated_at`).
**It records progress; it does not decide which row wins.** Each row is compared with what the mart holds. This departs
from the brief's wording "only process rows newer than the watermark" on purpose: a file that arrives late (the
04-02 file before 04-01) is then applied without anyone running a manual command, and BKG-00012 is still not applied
(see edge cases). For a pull from a live source, the extract boundary would be `watermark − 1 day` (setting
`extract_lookback_days`), which is safe because the merge is idempotent.

**Assumption:** the initial files have no `updated_at`, so initial rows count as updated at the extract time
`2024-03-28 00:00:00` (the brief's watermark start). Under another reading, BKG-00012 (03-20) and CUST00010's Gold row
(03-28 08:00) would be decided differently.

### Edge cases found in the delta

| Case | Rows | What we did |
|---|---|---|
| Same booking twice in one file, different content | BKG-00002 (03-28 15:00 no change; 03-29 `cnx`, revenue 0) | dedup keeps the 03-29 row → booking cancelled; earlier row logged `booking_deduplicated` |
| Exact duplicate rows | BKG-10004, BKG-10018; CUST00010 Platinum | dropped, logged `deduplicated` |
| Update older than what we hold | BKG-00012 (`updated_at` 03-20 < 03-28; would move status back to `confirmed`) | not applied, `stale_update` (`skipped`) |
| Booking changes | BKG-00003, 00006 (checked out), 00010 (4 → 6 nights, +7.26M), 00011 (cancelled, revenue 0), 00013 (discount applied, 32.5M → 29.3M) | updated by the MERGE |
| Late-arriving March stays | BKG-10048, 10049, 10050 (check-in 03-22..03-27, not in the 28 Mar extract) | inserted; they change March revenue |
| Booking for an unknown customer | BKG-10047 → CUST19999 | inferred member, `orphan_customer_id` (`flagged`) |
| Bookings for customers that exist only in the delta | BKG-10041..10046 → CUST10001..06 | customers load before facts → real versions, not inferred |
| Two tier changes for one customer in one file | CUST00006 Silver → Gold (03-30 10:30) → Platinum (03-31 18:10) | 3 versions |
| Row after the watermark that changes nothing | CUST00010 Gold at 03-28 08:00 | no-op, no new version |
| Tier spelling | "gold" (CUST00012), "SILVER" (CUST00020) | cleaned by `seeds/tier_map.csv` before the change test |
| Blank tier → real tier | CUST00001 → Bronze | new version (Unknown, then Bronze) |
| Type 1 change only | CUST00011 phone filled, CUST00002 email fixed | updated in place on all versions, no new version |
| New customers | CUST10001..06 | version 1 from 1900-01-01 |
| New city value | "Perth" (new customer) | stored as given (city is free text) |
| Facts after a tier change | POS-011464 (CUST00001), POS-011447 (CUST00024), both on 03-30 | re-keyed to the new version (2 rows) |
| Revenue rules differ between raw and delta | discount ignored in raw totals, included in new delta totals; resent BKG-00002 and BKG-00012 carry the raw value | per-row `is_discount_in_source_total`: raw → apply the discount; delta → trust the total, unless the booking is resent with the same total and discount (then the stored basis is kept) |
| Cancelled booking whose source revenue is 0 | BKG-00002, BKG-00011 | `booking_value_idr_amount` keeps the source value; `revenue_idr_amount` = 0, so it adds nothing to reports |

### Idempotency — run 1 vs run 2 of the same batch

| Count | Run 1 | Run 2 |
|---|---|---|
| bookings staged | 57 | 57 |
| inserted / updated | 50 / 6 | 0 / 0 |
| skipped stale / unchanged | 1 / 0 | 1 / 56 |
| deduplicated in file | 3 | 3 |
| customer versions closed / inserted | 7 / 8 | 0 / 0 |
| new customers / SCD1-only updates / no-op events | 6 / 2 / 1 | 0 / 0 / 17 |
| facts re-keyed | 2 | 0 |

Tests (`tests/integration/test_idempotency.py`): after run 2, a fingerprint of **every mart table** and `meta.dq_issue`
equals the one after run 1, and `updated_at` does not move. The same business result comes out when the delta rows are
reversed, split into two batches, or split with the later batch applied first. `rebuild` from raw gives the incremental
result. Each of these tests was seen to fail on purpose: with the MERGE guard removed, or with the re-key disabled.

### How did March 2024 revenue by hotel change after the increment? (R3.6)

Room revenue in IDR, from the source totals after discount (no FX), split across the nights of each stay, March nights only; cancelled and no-show
count as zero (`meta.report_snapshot`, `after_initial` vs `after_2024-04-01`). The test pins these values, which were
also computed independently from the CSVs in plain Python:

| Hotel | Before | After | Change | Why |
|---|---|---|---|---|
| Alaya Ubud | 1,753,130,074.51 | 1,760,394,812.51 | **+7,264,738.00** | BKG-00010 extended from 4 to 6 nights (03-18..03-23) |
| Bisma Eight | 1,762,857,947.24 | 1,744,693,921.64 | **−18,164,025.60** | BKG-00002 cancelled (−25,364,025.60, its 6 March nights after its 3% discount); late booking BKG-10049 (+7,200,000.00) |
| The Mulia Nusa Dua | 1,856,646,987.49 | 1,892,006,987.49 | **+35,360,000.00** | late bookings BKG-10048 (+15,600,000, 03-22..03-24) and BKG-10050 (+19,760,000, 03-27..03-30) |
| Katamama Resort, Komaneka Bisma, The Layar Seminyak | — | — | 0 | no March change (BKG-00003 and BKG-00006 only changed status) |
| **Total** | 10,607,975,301.44 | 10,632,436,013.84 | **+24,460,712.40** | |

Why: one cancellation, one extended stay, and three March stays that were missing from the 28 Mar extract. The other
delta changes fall outside March: BKG-00011 and BKG-00013 are January stays, and 47 of the 50 new bookings check in
during April or later. Under our earlier defaults (revenue as given, month by check-in) Bisma Eight showed −18,948,480;
the difference is the 3% discount on BKG-00002, now that the raw total is taken after discount.

## 6. Where data-quality tests live

- **Row level, in staging** (`sql/20_staging`): each rule writes `meta.dq_issue`; a bad row is repaired, flagged or kept
  out, never silently lost; `meta.v_batch_reconciliation` checks the counts.
- **Blocking, after the mart changes** (`sql/90_checks`, run inside the batch transaction): every fact key resolves;
  SCD2 has no overlapping versions and exactly one current version; `loyalty_tier` holds accepted values; the MERGE source
  has one row per key (DuckDB applies one of several matching source rows without an error — measured); every staged
  booking has exactly one planned outcome and the MERGE's `RETURNING` actions match it. Key uniqueness is enforced by PRIMARY KEY constraints. A failure rolls back the
  batch and leaves the watermark where it was (tested).
- **Unit and integration tests** (`tests/`): exact expected counts from the real files, plus YAML scenarios for late files.

## 7. Backfill (a bug in the March data)

Fix the staging rule or seed, then `uv run heyrcg rebuild`. Raw keeps every batch, so the mart is rebuilt by replaying
the initial batch and every delta in order through the same SQL. If a delivered file itself was wrong, put the corrected
file in place and run `uv run heyrcg rebuild --from <batch>`: that batch and later ones are landed again first. A plain
re-run cannot fix logic, because the `updated_at` guard keeps rows whose timestamp did not change. At 100× this is a full
replay (fine for DuckDB at this size; in a warehouse, replay only the affected date partitions — see §10).

## 8. Requirements traceability

| Req | Where | Test | Status |
|---|---|---|---|
| R1.1–R1.5 staging | `sql/20_staging/` | `test_staging.py` | done |
| R2.1 SCD2 + SCD1 choice | `30_mart/04_dim_customer_initial.sql`, `40_incremental/02_customer_scd2.sql` | `test_customer_scd2.py` | done |
| R2.2–R2.5 dims and facts | `sql/30_mart/` | `test_mart.py`, `test_initial.py` | done |
| R2.6 surrogate keys, as-of join | `30_mart/06_fact_bookings_source.sql` | `test_fact_bookings_customer_asof` | done |
| R2.7 audit columns | all mart tables | `test_audit_columns_unchanged_on_rerun` | done |
| R2.8 null strategy | §4 | staging and mart tests | done |
| R2.9 the two questions | `sql/50_reports/02_report_views.sql` | `TestReportViews` | done |
| R2.10 bonus | `dim_product` only; marketing landed in raw only | — | partly |
| R3.1 watermark | `meta.watermark`, `07_watermark_advance.sql` | watermark tests | done, **departs from the brief's wording** (§5) |
| R3.2 MERGE, no rebuild | `04_fact_bookings_merge.sql` | `test_incremental_booking_counts` | done |
| R3.3 SCD2 incremental | `02_customer_scd2.sql` | `TestScd2Delta`, `TestScd2LateFiles` | done |
| R3.4 idempotency | — | `test_idempotency.py` | done |
| R3.5 edge cases | table in §5 | per-case tests | done |
| R3.6 March change | `meta.report_snapshot` | `test_march_revenue_change` | done |
| R3.7 untrusted delta | same staging SQL | `TestStagingBookingsDelta` | done |
| R4.1–R4.3 | §10 | — | done |

## 9. Business rules confirmed by the hiring team

Questions were sent on 2026-11-28 and answered the same day. Each answer is the default of one setting in
`heyrcg/config.py`; changing a setting and running `heyrcg rebuild` recomputes everything. Effect on March 2024,
compared with the defaults we used before the answers:

| Question | Answer | Setting | Effect on March 2024 |
|---|---|---|---|
| Revenue before or after discount? | After discount; the raw file is a source bug | `revenue_basis = net` (source total, discount applied where missing; no FX) | room revenue 10,632.4M instead of 12,109.0M as given (−1,476.6M, −12.2%), same month basis |
| Which date puts revenue in a month, and which statuses count? | Each night of the stay; cancelled and no-show count as zero | `revenue_month_basis = stay_night`, `revenue_statuses` unchanged | revenue moves between months: stays that run past 31 Mar now put part of their value in April (817.1M in April after the delta) |
| What is a "guest" for F&B per guest? | Distinct customers with a stay at that hotel in the month; all F&B revenue, with or without a customer id | `fnb_guest_basis = staying_guest` | e.g. Alaya Ubud 1,176,717 per guest (145 staying guests) instead of 306,283 (371 F&B customers, known-customer revenue only) |
| POS rows dated on/after the 28 Mar extract? | Keep them and note them | `include_after_extract_pos = True` | 579 rows, 127.1M IDR, now counted: March F&B 894.5M instead of 767.3M |

## 10. Part 4 answers

### 10.1 Snowflake with 500M rows in `fact_bookings`, and how Fabric compares

- **Clustering.** Cluster on booking created date (`created_date_key`). New and changed bookings arrive in created-date
  order, so the natural order is kept and automatic clustering has little to do (watch `AUTOMATIC_CLUSTERING_HISTORY`).
  Revenue queries filter by check-in, but check-in is at most 90 days after created date in this data, so a report can add
  `created_date_key BETWEEN check-in month − 90 days AND month end` and still prune well.
- **A MERGE that does not scan the table.** `booking_id` is not clustered, so add a range on the clustered column to the
  `ON` clause, taken from the delta itself: `AND tgt.created_date_key BETWEEN :min_created AND :max_created`. Snowflake
  prunes micro-partitions by their min/max metadata. The SCD2 re-key uses the same idea (customer + date window).
  Micro-partitions are immutable, so an update rewrites every partition it touches; what matters is how many. In our
  DuckDB benchmark (20M rows, 163 row groups; a DuckDB result, not Snowflake), 1,000 late tier events re-keyed ~1,000 rows
  and touched **1–4 row groups when the table was ordered by date, but 162–163 (~100%) in random order**.
- **Warehouse size and predictable cost.** The daily delta is small: an X-Small or Small warehouse for loads, a separate one
  for BI, `AUTO_SUSPEND = 60`, a resource monitor with a monthly credit quota, query tags per job. Size up only for a
  backfill, and replay only the affected date range. Check `QUERY_HISTORY` partitions scanned vs total after each change.
- **Fabric.** In a **Lakehouse** (Delta tables, Spark), MERGE/UPDATE with deletion vectors marks changed rows instead of
  rewriting files at once; OPTIMIZE (or REORG) rewrites later, and V-Order/Z-Order on created date plays the role of
  clustering. A **Warehouse** gives T-SQL and the same table format; check its current MERGE support before relying on it.
  The main difference is **shared capacity**: a large backfill consumes the same capacity units as the reports and can
  throttle them, so schedule it off-peak or on a separate capacity. Snowflake isolates this by giving each workload its own warehouse.

Sources: [Snowflake micro-partitions & clustering](https://docs.snowflake.com/en/user-guide/tables-clustering-micropartitions),
[Snowflake adaptive DML write path](https://www.snowflake.com/en/blog/engineering/adaptive-warehouses-dml-performance/),
[Fabric Delta deletion vectors](https://learn.microsoft.com/en-us/fabric/data-engineering/delta-lake-deletion-vectors),
[Fabric Delta optimization & V-Order](https://learn.microsoft.com/en-au/fabric/data-engineering/delta-optimization-and-v-order).

### 10.2 Note to a General Manager (Bisma Eight)

> Hi, a quick note about your March room revenue. We found that the booking system's revenue figures did not subtract
> guest discounts, even when a discount was given. Head office confirmed the discounted price is the right number, so we
> now take the discount off those figures. For Bisma Eight, March room revenue is now about 1.74 billion rupiah instead
> of 1.97 billion, roughly 230 million lower. Nothing changed at the hotel; the old number was too high.
>
> We also count each night of a stay in the month it happens, so a stay that runs into April is now split between the two
> months. And the latest update moved March down by about 18 million more: one guest cancelled a 25.4 million stay, and one
> 7.2 million stay reached us late.
>
> Please tell us if these figures do not match your front-desk records.

### 10.3 An AI assistant over the mart

- **A semantic layer between the assistant and the tables.** Metrics are defined once ("room revenue" =
  `revenue_idr_amount` split per night, "F&B per guest" = the view's rule). The assistant chooses metrics,
  dimensions and filters from that layer; it does not write free SQL against raw or staging tables. Every answer shows the
  metric definition it used and the data's freshness (the watermark).
- **Each manager sees only their hotel, enforced in the warehouse, not in the prompt.** An entitlement table maps
  user → `hotel_id` (the hotel **business key**, so it survives a rebuild that renumbers `hotel_sk`). A row access policy
  (Snowflake) or row-level security (Fabric) filters every fact and view by the session user. The assistant connects with
  that user's identity and a read-only role, so even a wrong generated query cannot return another hotel's rows.
- **Guardrails:** result size and cost limits, logging of every question and query, and a test set of known questions with
  known answers (e.g. the R3.6 table) that runs whenever metrics or prompts change.

## 11. How AI was used

Claude Code (Anthropic) was used throughout, under my direction:

- **Profiling and gap report:** scripts profiled the six CSVs (formats, duplicates, orphans, delta overlaps). I checked the
  findings and sent the open questions in §9 to the hiring team.
- **Design:** the assistant proposed options; I made the decisions — DuckDB + SQL + a Python runner, revenue "as given",
  **SCD2 split in place** for late files (after asking for its cost at scale to be measured, §10.1), Unknown tier opens a
  version, and the watermark comparing every row. Each design section was reviewed by a separate reviewer agent before I
  approved it.
- **Code:** written test-first (125 tests). Tests that guard important behaviour were also shown to fail on purpose.
  I reviewed the code and can walk through each step.
- **Checks on the AI's work:** expected numbers in the tests were cross-checked against the raw files. Two mistakes made
  during the work were caught by tests — dq rows that changed on a rerun, and a reconciliation that was wrong after the merge —
  and both are fixed with regression tests. Three independent review agents (spec verifier, standards reviewer, code
  reviewer) then checked the branch; their 18 findings were fixed with a failing test first (`tests/integration/test_hardening.py`).

## 12. How to add a source

1. Add the raw table to `sql/10_raw/01_raw_tables.sql` and its name to `landing.SourceTable`.
2. Put files as `data/initial/raw_<entity>.csv` / `data/delta/delta_<entity>_<batch>.csv` (discovered by name).
3. Add `sql/20_staging/NN_stg_<entity>.sql` (write `meta.dq_issue` rows; add it to `09_dq_reconcile.sql`).
4. Add dimension or fact SQL in `sql/30_mart/` and, if it changes incrementally, a MERGE in `sql/40_incremental/`
   listed in `constants.INCREMENTAL_SQL_FILES`.
5. Add tests with exact expected counts.
