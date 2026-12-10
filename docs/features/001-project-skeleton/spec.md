# Spec: project-skeleton

## Why
Every later feature needs the same workspace, tooling, shared domain types and message format.
Building them once, with tests and CI on Windows and Linux, stops each service from inventing its own.

## What
- A uv workspace with two shared packages, `domain` and `contracts`, and the folder layout from the
  constitution.
- `domain` knows the three instruments (MNQ, MES, MGC), converts prices to and from int64 x100,
  and maps a UTC bar time to its CME trading day.
- `contracts` defines the 1-minute bar message with `schema_version`, its NATS subject, and
  encode/decode functions.
- A local NATS config with JetStream and a short guide to run it on Windows and Linux.
- ruff, pytest and a CI workflow that runs both on Windows and Linux.

## Acceptance criteria
- AC1: When `uv sync` then `uv run pytest` run at the repo root, all tests pass on Windows.
- AC2: When `uv run ruff check .` and `uv run ruff format --check .` run, both report no issues.
- AC3: When asked for MNQ, MES or MGC, `domain` returns tick size, point value and price scale
  (MNQ 0.25 / $2, MES 0.25 / $5, MGC 0.10 / $10 per point).
- AC4: When a decimal price is converted to int64 x100 and back, the value is unchanged; a price
  off the instrument's tick grid is rejected.
- AC5: When given a UTC time, the session function returns the CME trading day (session 18:00 to
  17:00 America/New_York, the day the session closes); a time inside the 17:00-18:00 break, or on
  a Saturday, returns no trading day. Daylight saving changes are covered by tests.
- AC6: When a bar message is encoded and decoded, the result equals the original, and decoding a
  message with an unknown `schema_version` raises a typed error.
- AC7: When `nats-server -c infra/nats/nats.conf` runs, JetStream starts with a store dir under
  the git-ignored `var/` folder.
- AC8: The CI workflow runs lint and tests on `windows-latest` and `ubuntu-latest`.

## Out of scope
- Any service process, Parquet storage, the NinjaTrader bridge, orders.
- Exchange holidays (handled with the calendar in bar-store).
