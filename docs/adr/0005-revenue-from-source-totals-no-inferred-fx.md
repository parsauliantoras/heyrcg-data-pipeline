# ADR-0005: Booking revenue comes from the source total after discount, decided per row, with no inferred FX

**Status:** Accepted
**Date:** 2026-11-28
**Related:** supersedes ADR-0002; spec §11; `sql/20_staging/01_stg_bookings.sql`, `meta.fact_bookings_load_state`

## Context
The hiring team answered: revenue is after discount, and the raw file's undiscounted totals are a source bug. Raw
`TotalRevenue_IDR` never includes `discount_pct` (1,475 of 1,475 discounted IDR rows). New delta bookings always include
it. Two existing bookings are resent in the delta with the same total and discount (BKG-00002, BKG-00012), so they carry
the raw value. The data has no FX table; FX rates can only be inferred from the totals themselves.

## Decision
`revenue_idr_amount` = `TotalRevenue_IDR` (already IDR) when the discount is in it, else total × (1 − discount). The
choice is per row, stored as `is_discount_in_source_total`: raw → false; delta → true, unless the booking is resent with
the same total and discount, then the stored basis in `meta.fact_bookings_load_state` is kept. A missing total is computed
only for IDR bookings (rate × nights × (1 − discount)); non-IDR missing totals stay NULL and are flagged
`revenue_missing_no_fx` (38 rows). No FX rate is used anywhere; the FX seed was removed.

## Consequences
Every revenue number traces to a source value or to an IDR rate. March 2024 room revenue: 10,632.4M IDR (12,109.0M as
given). 38 non-IDR bookings are missing from revenue until an official FX table exists; that table would go into a seed
with no code change. `meta.fact_bookings_load_state` is updated only for each batch's applied rows. In the mart,
`booking_value_idr_amount` is this value and `revenue_idr_amount` is the final revenue (0 for cancelled / no-show).

## Why not the alternatives
- **Recompute rate × nights × inferred FX × (1 − discount):** complete totals, but every non-IDR amount would depend on
  rates we guessed from the data (AUD even differs between files: 10,200 vs 10,400). The owner rejected that risk.
- **Discount the source total for every row:** discounts new delta bookings twice.
- **Per-file rule (raw → apply, delta → trust):** identical numbers on this data, but a future resend of an old raw
  booking would keep its undiscounted total.
