-- Raw landing tables: every source column as VARCHAR with the source header name, plus lineage.
-- Append-only across batches, replaced within a batch (see heyrcg/landing.py).
CREATE TABLE IF NOT EXISTS raw.bookings (
  BookingID VARCHAR,
  hotel_name VARCHAR,
  RoomType VARCHAR,
  customer_id VARCHAR,
  CustomerName VARCHAR,
  customer_email VARCHAR,
  CheckInDate VARCHAR,
  check_out_date VARCHAR,
  nights VARCHAR,
  booking_status VARCHAR,
  channel VARCHAR,
  BookingSource VARCHAR,
  RatePerNight VARCHAR,
  Currency VARCHAR,
  TotalRevenue_IDR VARCHAR,
  discount_pct VARCHAR,
  is_loyalty_member VARCHAR,
  created_at VARCHAR,
  updated_at VARCHAR,
  batch_id VARCHAR NOT NULL,
  source_file VARCHAR NOT NULL,
  source_row_no INTEGER NOT NULL,
  loaded_at TIMESTAMP NOT NULL
);

CREATE TABLE IF NOT EXISTS raw.customers (
  customer_id VARCHAR,
  full_name VARCHAR,
  email VARCHAR,
  phone VARCHAR,
  city VARCHAR,
  nationality VARCHAR,
  loyalty_tier VARCHAR,
  joined_date VARCHAR,
  updated_at VARCHAR,
  batch_id VARCHAR NOT NULL,
  source_file VARCHAR NOT NULL,
  source_row_no INTEGER NOT NULL,
  loaded_at TIMESTAMP NOT NULL
);

CREATE TABLE IF NOT EXISTS raw.pos_transactions (
  pos_transaction_id VARCHAR,
  outlet_name VARCHAR,
  hotel_name VARCHAR,
  transaction_date VARCHAR,
  customer_id VARCHAR,
  item_name VARCHAR,
  category VARCHAR,
  quantity VARCHAR,
  unit_price VARCHAR,
  total_amount VARCHAR,
  payment_method VARCHAR,
  staff_id VARCHAR,
  batch_id VARCHAR NOT NULL,
  source_file VARCHAR NOT NULL,
  source_row_no INTEGER NOT NULL,
  loaded_at TIMESTAMP NOT NULL
);

CREATE TABLE IF NOT EXISTS raw.marketing_performance (
  row_id VARCHAR,
  campaign_name VARCHAR,
  Platform VARCHAR,
  hotel VARCHAR,
  Date VARCHAR,
  impressions VARCHAR,
  Clicks VARCHAR,
  spend_idr VARCHAR,
  conversions VARCHAR,
  bookings_generated VARCHAR,
  Revenue_Generated_IDR VARCHAR,
  ad_creative_id VARCHAR,
  target_audience VARCHAR,
  batch_id VARCHAR NOT NULL,
  source_file VARCHAR NOT NULL,
  source_row_no INTEGER NOT NULL,
  loaded_at TIMESTAMP NOT NULL
);
