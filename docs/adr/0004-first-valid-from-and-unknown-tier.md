# ADR 0004 — First version from 1900-01-01; Unknown tier is a value

- Status: accepted (owner, 2026-11-28)

## Context
Raw customers have no effective date and 178 blank tiers. 29 bookings were created before the customer's `joined_date`.
New customers CUST10001–06 have bookings created on 03-28 but their rows are stamped 03-29.

## Decision
Every customer's first version starts `1900-01-01 00:00:00`, whichever file it comes from; only later tier changes use
`updated_at`. A blank tier is stored as `Unknown` and compared with `IS DISTINCT FROM`, so blank → Bronze (CUST00001) opens
a new version.

## Alternatives
`valid_from = joined_date` (leaves 29 bookings without a version); fill the first version in place when a tier first appears
(no re-key, but claims a tier we never saw at that time).

## Consequences
Every booking finds a version. History shows only what we knew and when. A booking on the same day as a tier change (date
read as midnight) stays on the old version — a stated limit; no existing booking is affected.
