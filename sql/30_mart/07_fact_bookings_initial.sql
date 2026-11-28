-- fact_bookings initial build: one row per booking_id, physically ordered by booking created date (docs/specs §8).

CREATE OR REPLACE TABLE mart.fact_bookings AS
SELECT
  FBS.*,
  current_localtimestamp() AS created_at,
  current_localtimestamp() AS updated_at
FROM
  stg.fact_bookings_source AS FBS
ORDER BY
  FBS.booking_created_at;

ALTER TABLE mart.fact_bookings ADD PRIMARY KEY (booking_id);

-- Outcome per staged booking, read by the merge-count balance check.
CREATE OR REPLACE TABLE stg.merge_outcome AS
SELECT
  STB.booking_id,
  'inserted' AS merge_outcome
FROM
  stg.bookings AS STB;
