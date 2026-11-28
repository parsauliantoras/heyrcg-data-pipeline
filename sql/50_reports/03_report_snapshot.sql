-- Save monthly revenue by hotel under a name (after_initial, after_<batch>), so a batch's effect
-- on reported numbers can be compared (README answer to brief R3.6).
DELETE FROM meta.report_snapshot
WHERE
  snapshot_name = GETVARIABLE('snapshot_name');

INSERT INTO meta.report_snapshot (
  snapshot_name, month_start_date, hotel_name, room_revenue_idr_amount, fnb_revenue_idr_amount, total_revenue_idr_amount
)
SELECT
  GETVARIABLE('snapshot_name') AS snapshot_name,
  RMR.month_start_date,
  RMR.hotel_name,
  RMR.room_revenue_idr_amount,
  RMR.fnb_revenue_idr_amount,
  RMR.total_revenue_idr_amount
FROM
  mart.rpt_monthly_revenue_by_hotel AS RMR
WHERE
  RMR.month_start_date IS NOT NULL;
