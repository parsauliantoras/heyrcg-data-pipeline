-- Hotel dimension (SCD1), from every hotel seen in staged bookings and POS. hotel_sk -1 = unknown.
CREATE OR REPLACE SEQUENCE mart.seq_hotel_sk START 1;

CREATE OR REPLACE TABLE mart.dim_hotel (
  hotel_sk INTEGER PRIMARY KEY DEFAULT NEXTVAL('mart.seq_hotel_sk'),
  hotel_id VARCHAR NOT NULL UNIQUE,
  hotel_name VARCHAR NOT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_LOCALTIMESTAMP(),
  updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_LOCALTIMESTAMP()
);

INSERT INTO mart.dim_hotel (hotel_sk, hotel_id, hotel_name)
VALUES (-1, 'unknown', 'Unknown');

INSERT INTO mart.dim_hotel (hotel_id, hotel_name)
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
  MIN(HSN.hotel_name) AS hotel_name
FROM
  hotels_seen AS HSN
GROUP BY
  HSN.hotel_id
ORDER BY
  HSN.hotel_id;
