# ADR 0003 — SCD2 split in place for late customer files

- Status: accepted (owner, 2026-11-28)

## Context
A tier change can arrive after a later one (the 04-02 file after 04-01). Bookings are safe (each row is compared with the
mart), but the customer history would need a version inside a period that is already closed.

## Decision
One rule for every tier event at time t: find the version V covering t; same tier → no-op; else V ends at t and a new
version starts at t — or, if the next version has the event's tier, that version is extended back. Never delete a version.
Re-key facts inside each new window (bookings by created date, POS by transaction date) in one UPDATE per run with a
date-window predicate. The watermark records progress but never decides which row wins.

## Alternatives
Detect the late file, stop, and require `rebuild --from <batch>` — simpler, but needs a manual command in daily
operation, which the owner did not want.

## Consequences
Cost depends on physical order. DuckDB benchmark (20M bookings, 163 row groups, 1-day windows): 10–1,000 late events touch
1–4 row groups when the fact is ordered by created date, but up to 163 (100%) in random order. So facts are kept ordered
by the as-of date, and in Snowflake/Fabric clustered on it (micro-partitions are immutable; Delta deletion vectors defer the
rewrite). Departs from the brief's wording "only process rows newer than the watermark" — explained in the README.

## Sources
<https://docs.snowflake.com/en/user-guide/tables-clustering-micropartitions> ·
<https://learn.microsoft.com/en-us/fabric/data-engineering/delta-lake-deletion-vectors>
