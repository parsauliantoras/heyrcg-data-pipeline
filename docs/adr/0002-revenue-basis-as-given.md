# ADR 0002 — Booking revenue "as given by the source"

- Status: **superseded** on 2026-11-28 by the hiring team's answer: revenue after discount (see the end of this ADR)

## Context
Raw `TotalRevenue_IDR` = rate × nights × FX and ignores `discount_pct` (1,475 of 1,504 discounted IDR rows). In the delta,
new bookings apply the discount (ratio 0.85/0.90/0.95) while most existing bookings sent again do not (BKG-00013 does).
AUD converts at 10,200 in raw and 10,400 in the delta. 140 raw rows have no revenue.

## Decision
Keep three columns — source, gross (rate × nights × FX seed), net (gross × (1 − discount)) — and report
`revenue_idr_amount` = source value, filled with gross when missing (`config.revenue_fill_basis`). Never fill revenue for
cancelled or no-show bookings. FX comes from `seeds/fx_rate.csv` by effective date, because an FX rate implied from a batch
that mixes discounted and undiscounted rows is wrong.

## Alternatives
Gross for all rows (one basis, but overrides the discount the delta applied); net for all rows (one basis, but lowers every
raw number).

## Consequences
The basis is mixed in the delta and the README says so. Changing the answer is one setting plus `rebuild`; March room
revenue with net fill is 11,837.3M instead of 11,899.1M.

## Update — hiring team answer and owner decision (2026-11-28)
Hiring team: "After discount. Treat the raw file as a source bug and apply discount_pct."
Owner: do not use FX rates we inferred ourselves. So revenue starts from the source total `TotalRevenue_IDR` (already
in IDR) and the discount is applied only where it is not in the total yet — decided per row, without FX:
- raw file → never in the total (1,475 of 1,475 discounted IDR rows) → total × (1 − discount);
- delta, new booking or changed total/discount → the delta system includes it (all discounted IDR new bookings) → total;
- delta, booking resent with the same total and discount → carried raw value → the stored basis is kept
  (`meta.booking_revenue_basis`, column `is_discount_in_source_total` on the fact).
A missing total is computed only for IDR (rate × nights × (1 − discount)); 38 non-IDR bookings stay NULL and are
flagged `revenue_missing_no_fx`. The FX seed was removed. March 2024 room revenue: 10,632.4M instead of 12,109.0M as given.
A per-file rule (raw → apply, delta → trust) gives the same numbers on this data; the per-row rule also handles future
resends of old bookings.
