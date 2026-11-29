-- Every staged booking has exactly one planned outcome, and the MERGE did exactly what was planned:
-- INSERT actions = inserted; UPDATE actions = updated; nothing else (from RETURNING merge_action).
-- 'refreshed' changes only meta.fact_bookings_load_state, not the fact.
WITH planned_counts AS (
  SELECT
    COUNT(*) AS num_outcomes,
    COUNT(DISTINCT MOU.booking_id) AS num_distinct_outcomes,
    COUNT(*) FILTER (WHERE MOU.merge_outcome = 'inserted') AS num_planned_inserts,
    COUNT(*) FILTER (WHERE MOU.merge_outcome = 'updated') AS num_planned_updates
  FROM
    stg.merge_outcome AS MOU
),

performed_counts AS (
  SELECT
    COUNT(*) FILTER (WHERE MAC.merge_action = 'INSERT') AS num_inserts,
    COUNT(*) FILTER (WHERE MAC.merge_action = 'UPDATE') AS num_updates,
    COUNT(*) FILTER (WHERE MAC.merge_action NOT IN ('INSERT', 'UPDATE')) AS num_other_actions
  FROM
    stg.merge_actions AS MAC
)

SELECT
  PLC.num_outcomes,
  PLC.num_planned_inserts,
  PFC.num_inserts,
  PLC.num_planned_updates,
  PFC.num_updates
FROM
  planned_counts AS PLC
CROSS JOIN
  performed_counts AS PFC
WHERE
  PLC.num_outcomes <> (SELECT COUNT(*) FROM stg.bookings)
  OR PLC.num_distinct_outcomes <> PLC.num_outcomes
  OR PLC.num_planned_inserts <> PFC.num_inserts
  OR PLC.num_planned_updates <> PFC.num_updates
  OR PFC.num_other_actions > 0;
