-- Add hotels first seen in this batch (SCD1 insert), so their facts never fall back to -1.
INSERT INTO mart.dim_hotel (hotel_id, hotel_name, batch_id)
WITH hotels_seen AS (
  SELECT
    STB.hotel_id,
    STB.hotel_name
  FROM
    stg.bookings AS STB
  WHERE
    STB.hotel_id IS NOT NULL
  UNION
  SELECT
    STP.hotel_id,
    STP.hotel_name
  FROM
    stg.pos_transactions AS STP
  WHERE
    STP.hotel_id IS NOT NULL
)

SELECT
  HSN.hotel_id,
  MIN(HSN.hotel_name) AS hotel_name,
  GETVARIABLE('batch_id') AS batch_id
FROM
  hotels_seen AS HSN
WHERE
  NOT EXISTS (
    SELECT
      1
    FROM
      mart.dim_hotel AS DHO
    WHERE
      DHO.hotel_id = HSN.hotel_id
  )
GROUP BY
  HSN.hotel_id
ORDER BY
  HSN.hotel_id;
