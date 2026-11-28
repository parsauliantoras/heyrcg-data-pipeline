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

## Update — hiring team answer (2026-11-28)
"After discount. Treat the raw file as a source bug and apply discount_pct." The default is now
`config.revenue_basis = net`: revenue = rate × nights × FX × (1 − discount) for every booking. We recompute from the rate
instead of discounting the source total, because new delta rows already apply the discount and would otherwise be
discounted twice. 2,563 bookings get lower revenue; other differences from the source total are ≤ 553 IDR (rounding).
Effect: March 2024 room revenue 10,815.8M instead of 12,323.3M as given (per-night basis). `as_given` and `gross` remain
available as settings.
