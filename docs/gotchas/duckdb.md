# DuckDB gotchas (1.4 LTS)

- **MERGE with two source rows for one target row** → no error; one row is applied silently. → Deduplicate every MERGE
  source and keep a blocking check for one source row per key (`sql/90_checks/06_merge_source_unique.sql`).
- **`rowid` of rows inserted inside an open transaction** → huge values (≈ 3.6e16), so `CAST(rowid + 1 AS INTEGER)`
  overflows. → Use `rowid - MIN(rowid) + 1` for a file row number (`heyrcg/landing.py`).
- **`MERGE ... RETURNING` can name only target columns** → `RETURNING merge_action, src.id` fails with "Referenced table
  not found". → Return target columns (`RETURNING merge_action, booking_id`).
- **`md5(concat_ws('|', ...))` as a change hash** → `concat_ws` drops NULLs, so a value moving between columns hashes the
  same. → Hash `CAST(ROW(...) AS VARCHAR)`.
- **`getvariable()` in views or checks** → NULL in any other session (DBeaver, `heyrcg check`), so comparisons silently
  pass. → Store settings in a table (`meta.report_config`) or set the variables before running checks.
- **`DATE + range()` value** → binder error (BIGINT). → `CAST(offset AS INTEGER)`.
- **Slug keys with `[^a-z0-9]+`** → every non-Latin name becomes `''` and collapses into one key. → `strip_accents`, then
  `[^\p{L}\p{N}]+`, and `NULLIF(..., '')`.
- **Multi-statement SQL that reads a table created earlier in the same file** works; a `CREATE MACRO` parameter named like a
  column in its subquery fails with "Conflicting column names". → Name macro parameters distinctly.
- **DBeaver keeps the DuckDB file open** → `IO Error: Could not set lock on file ... held in dbeaver`, so `heyrcg initial`
  or a read from another process fails. → Disconnect the DBeaver connection (or close DBeaver) before running the pipeline.
