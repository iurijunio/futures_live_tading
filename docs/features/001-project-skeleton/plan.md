# Plan: project-skeleton

## Approach
Root `pyproject.toml` declares a uv workspace (`packages/*`, later `services/*`) and holds the ruff
and pytest config. Each package has its own `pyproject.toml` with pinned dependencies and a `src/`
layout. `domain` has no runtime dependencies beyond the standard library (`zoneinfo`, `decimal`);
`tzdata` is pinned so Windows has the zone database. `contracts` depends on `domain` and `msgspec`.
One subtask: `tasks/001-skeleton.md`.

## Files and modules
- `pyproject.toml` - workspace, dev dependencies (ruff, pytest), ruff and pytest config.
- `.python-version`, `.gitignore`, `README.md` - Python 3.13, ignores `var/`, `.venv/`, run guide.
- `.github/workflows/ci.yml` - lint and tests on Windows and Linux.
- `infra/nats/nats.conf`, `infra/nats/README.md` - local JetStream server and how to install/run it.
- `packages/domain/src/domain/instruments.py` - `Instrument` (frozen dataclass) and the registry.
- `packages/domain/src/domain/prices.py` - decimal <-> int64 x100, tick-grid check.
- `packages/domain/src/domain/sessions.py` - UTC time -> CME trading day.
- `packages/contracts/src/contracts/bars.py` - `BarMessage` struct and encode/decode.
- `packages/contracts/src/contracts/subjects.py` - NATS subject names.
- `packages/contracts/src/contracts/errors.py` - `UnknownSchemaVersionError`.
- `packages/*/tests/test_<module>.py` - one test file per module.

## Contracts
- `BarMessage` v1 (owner `contracts`): `schema_version`, `symbol`, `ts` (UTC bar open, epoch ns),
  `open`, `high`, `low`, `close` (int64 x100), `volume` (int64). JSON encoding via msgspec.
- Subject `bars.m1.<SYMBOL>` (owner `contracts`).

## Tests
- AC1, AC2 -> run the commands at the repo root.
- AC3 -> `packages/domain/tests/test_instruments.py`
- AC4 -> `packages/domain/tests/test_prices.py`
- AC5 -> `packages/domain/tests/test_sessions.py` (winter, summer, DST switch days, break, Sunday open)
- AC6 -> `packages/contracts/tests/test_bars.py`
- AC7 -> start nats-server with the config, check the log line for JetStream.
- AC8 -> read `.github/workflows/ci.yml`.

## Risks
- `nats-server` may not be installed on the machine; AC7 then becomes evidence by config review
  and the README install steps.
