-- Report settings stored in a table, so the report views work in any session (DBeaver included),
-- not only where the pipeline set its DuckDB variables.
CREATE OR REPLACE TABLE meta.report_config AS
SELECT
  getvariable('revenue_month_basis') AS revenue_month_basis,
  CAST(getvariable('revenue_statuses') AS VARCHAR[]) AS revenue_statuses,
  getvariable('fnb_guest_basis') AS fnb_guest_basis,
  CAST(getvariable('include_after_extract_pos') AS BOOLEAN) AS include_after_extract_pos,
  current_localtimestamp() AS updated_at;
