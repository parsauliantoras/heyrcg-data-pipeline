# ADR 0002 — Booking revenue "as given by the source"

- Status: accepted (owner, 2026-11-28); open question 1 to the hiring team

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
