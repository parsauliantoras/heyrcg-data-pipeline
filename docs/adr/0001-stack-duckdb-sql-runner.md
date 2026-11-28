# ADR 0001 — DuckDB + plain SQL files + a Python runner

- Status: accepted (owner, 2026-11-28)

## Context
A take-home where Part 3 (MERGE, SCD2, idempotency) is weighed most and the candidate must walk through every line.
It must run locally from a clean clone.

## Decision
DuckDB `>=1.4.5,<1.5` (LTS, native `MERGE INTO` since 1.4), SQL files in numbered folders, run in order by
`heyrcg/runner.py`; config values passed as DuckDB variables; one transaction per batch.

## Alternatives
- **dbt-duckdb**: tests and lineage built in, but snapshots take one picture per run and lose chained changes inside one
  file (CUST00006 Silver → Gold → Platinum), so SCD2 needs custom macros anyway; more framework to explain.
- **MySQL** (already on the laptop): no `MERGE`, no `QUALIFY`; graders would need a running server.

## Consequences
Every step is visible SQL. We own the run order (`constants.INCREMENTAL_SQL_FILES`). Spike results on 1.4.5 and 2.0.1:
MERGE with two source rows for one target applies one of them **without an error** (so every MERGE source is
deduplicated and a blocking check asserts it); a failure inside `BEGIN` rolls back table and watermark together.

## Sources
<https://duckdb.org/docs/stable/sql/statements/merge_into> · <https://duckdb.org/docs/lts/guides/sql_features/merge.html> ·
<https://docs.getdbt.com/reference/resource-configs/duckdb-configs>
