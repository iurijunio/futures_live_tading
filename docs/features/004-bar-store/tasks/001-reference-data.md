# Task: reference data, registry, calendar and expiry rules

## Goal
Instruments, calendar groups and holidays become data in `config/market/`, loaded by one module in
`contracts` into new pure `domain` objects, covering AC15, AC18 (loader part) and AC19 of
`docs/features/004-bar-store/spec.md` (read the spec's "No instrument in code" and "Calendar"
sections and `plan.md`).

## Files
- `config/market/instruments.toml` - MNQ, MES (equity index group), MGC (metals group): tick size,
  point value, calendar group, listed months, expiry rule name, time and whether it was checked,
  check thresholds (spec defaults). Facts in `docs/research/cme-holiday-calendar.md`, section
  "Contract hours and expiry".
- `config/market/calendar_groups.toml` - weekly schedule, daily break, `market_wide_gap` minimum
  run (15) per group.
- `config/market/holidays/<group>.toml` - years declared complete, rows with date, kind
  (`holiday_closed`, `early_close`) and source URL. Draft 2019-2027; declare a year complete only
  if every row has a CME source you could read. Say in the report which years you declared.
- `packages/domain/src/domain/registry/`, `calendar/`, `expiry/` - new subjects as in `plan.md`.
- `packages/contracts/src/contracts/reference/` - TOML parsing (stdlib `tomllib`) into the domain
  objects; errors name the file and the row.
- Tests mirroring each folder, with fixture tables, not the real files.

## Limits
- Do not delete or change `domain/instruments.py`, `domain/sessions.py`, `contracts/bars.py` or
  anything in `bridge_client`; task 002 migrates them.
- `domain` reads no files and no clock. No instrument symbol in code outside tests.
- No new dependency.

## Done when
- `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` pass.
- Tests cover: trading day and expected minutes across the US DST changes of 2026 and 2027 (18:00
  ET = 22:00 UTC in summer, 23:00 UTC in winter), Sunday open, daily break, Saturday; a
  `holiday_closed` and an `early_close` row giving an irregular day; a year not declared complete;
  contract generation for both rules, including a third-last-business-day expiry next to a holiday;
  an unchecked expiry rule marking the last day unverified; loader errors naming file and row.
