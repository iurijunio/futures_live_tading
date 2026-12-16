# Task: shared service code, no copies

## Goal
Create `packages/service_kit` with the JSON-line `log_event`, and remove the copies the run 1 review
found, following the "Layout" rules of `docs/constitution.md` (`packages/service_kit/` and
`services/<name>/` items). Runs before tasks 003-006.

## Files
- `packages/service_kit/` - `pyproject.toml`, `src/service_kit/logging.py` with `log_event` (same
  output as today's two copies), `tests/test_logging.py`.
- `services/bar_store/src/bar_store/logging.py` and
  `services/history_backfill/src/history_backfill/logging.py` - delete; every import moves to
  `service_kit.logging`. Their logging tests move to the package or are deleted if duplicated.
- Both services' `pyproject.toml`, root `pyproject.toml` (`dependencies`, `[tool.uv.sources]`),
  `uv.lock`.
- `NS_PER_MINUTE` - defined once in a public `domain` module (for example `domain/bars.py` or the
  module that already holds bar time constants); `domain/bar_quality/models.py`,
  `domain/batch_checks/models.py` and `history_backfill/fetch/fetcher.py` import it from there.
- `MessageHeader` - one struct in a shared `contracts` module (for example `contracts/envelope.py`)
  used by `contracts/bar_store`, `contracts/alerts` and `contracts/bridge` when its fields are the
  same; keep any per-family `check_version` whose error type differs. Public names exported today
  stay importable from the same places.

## Limits
- No behavior change: log line format, message bytes and fixtures stay identical.
- `service_kit` imports nothing from `services/`; `domain` stays pure.
- No new third-party dependency.
- Do not touch `docs/` or `.flow/` except your report.

## Done when
- `uv sync --locked`, `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` pass.
- A search of `packages/*/src` and `services/*/src` finds one `def log_event`, one
  `NS_PER_MINUTE =` and one `class MessageHeader`; the report shows the search command and output.
- All existing fixture round-trip tests pass unchanged.
