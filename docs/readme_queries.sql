-- Queries behind the README numbers. Run after `heyrcg initial` and `heyrcg incremental --batch 2024-04-01`.

-- Staging actions per rule (README §3)
SELECT batch_id, rule_code, action, COUNT(*) AS num_rows FROM meta.dq_issue GROUP BY ALL ORDER BY batch_id, num_rows DESC;

-- Reconciliation (README §3)
SELECT batch_id, source_table, num_raw, num_staged, num_rejected, num_deduplicated, is_balanced FROM meta.v_batch_reconciliation;

-- Run counts (README §5 idempotency). Run the incremental twice to see run 2
SELECT run_id, batch_id, command, status, counts FROM meta.run_log ORDER BY run_id;

-- March room revenue before and after the delta (README §5, R3.6)
SELECT
  AFT.hotel_name,
  BEF.room_revenue_idr_amount AS before_idr,
  AFT.room_revenue_idr_amount AS after_idr,
  AFT.room_revenue_idr_amount - BEF.room_revenue_idr_amount AS change_idr
FROM meta.report_snapshot AS AFT
INNER JOIN meta.report_snapshot AS BEF
  ON BEF.hotel_name = AFT.hotel_name
  AND BEF.month_start_date = AFT.month_start_date
WHERE AFT.snapshot_name = 'after_2024-04-01'
  AND BEF.snapshot_name = 'after_initial'
  AND AFT.month_start_date = DATE '2024-03-01'
ORDER BY AFT.hotel_name;

-- SCD2 history of the customers changed by the delta
SELECT customer_id, version_no, loyalty_tier, valid_from, valid_to, is_current
FROM mart.dim_customer
WHERE customer_id IN ('CUST00001', 'CUST00006', 'CUST00010', 'CUST00012', 'CUST00016', 'CUST00020', 'CUST00024')
ORDER BY customer_id, valid_from;

-- POS rows after the extract (README §9)
SELECT COUNT(*), SUM(total_amount_idr) FROM mart.fact_pos_transactions WHERE is_after_extract;
