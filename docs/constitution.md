# Constitution

Rules every agent follows in this project. Short, checkable, no wishes.

## Stack
- Backend: Python 3.13, uv workspace (one `pyproject.toml` per package, versions pinned), Polars,
  DuckDB, PyArrow, `nats-py`, `msgspec` for bus messages. Rust only for a hot path that a benchmark
  proves slow, as a PyO3 module inside the package that owns it.
- Bus: NATS with JetStream, native binary on Windows and Linux. Local config in `infra/nats/`.
- Storage: 1-minute bars in Parquet (zstd, hive partitions `symbol=<S>/year=<YYYY>/`, year of the
  trading day), read with DuckDB through the manifest that `bar_store` publishes.
- NinjaTrader bridge: C# NinjaScript AddOn for NinjaTrader 8, Windows only.
- Test: `uv run pytest`. Lint and format: `uv run ruff check .` and `uv run ruff format --check .`.
- Target OS: Windows 11 and Linux. No OS-specific code outside `bridge/`; the
  single-instance lock uses `filelock`.

## Architecture
- `packages/domain/` - instruments, bars, sessions, orders, positions, risk rules. Pure Python: no
  NATS, no files, no network, no clock (time is passed in).
- `packages/contracts/` - every format that crosses a process boundary: bar file schemas and
  manifest, the loader of `config/market/`, and every message: bus subjects, `msgspec`
  structs with a `schema_version`, encode and decode. Bridge wire protocol lives here too.
- `packages/bridge_client/` - shared asyncio bridge client and fake bridge for tests; network code
  that imports `contracts` and `domain` but never another service.
- `packages/service_kit/` - runtime helpers that several services share and that are neither a
  format nor a domain rule (JSON-line logging today). Imports nothing from `services/`.
- `services/<name>/` - one process per service (`bar_store`, `history_backfill`, `live_bars`,
  `execution`, `risk_guard`, `strategy_runner`, `api_gateway`). A service imports `domain`, `contracts` and
  `service_kit`, and `bridge_client` when it talks to the bridge; never another service. Code two
  services need goes to one of these packages, never into a copy.
- `bridge/ninjatrader/` - the C# AddOn and its protocol docs. It talks only the protocol defined in
  `packages/contracts/`.
- `infra/` - NATS config, service run files. `scripts/` - one-off tools. `config/market/` - shared reference data in
  TOML (instruments, calendar groups, holidays), read only through `contracts`. Root holds only config.
- Tests mirror the code: `tests/` inside each package or service, `test_<module>.py`.
- Bars: `ts` is the bar open time in UTC (timezone-aware). Prices are int64 at price x 100, the same
  scale as `dataframe_trading`. Conversion to its session clock (New York + 6h) happens only in the
  strategy adapter.
- Trading day: computed in `domain` from the instrument's calendar group schedule, which is data
  (CME groups today: 18:00 to 17:00 America/New_York). No code names an instrument.

## Rules
- Code standard: `.flow/code-standards.md`. Everything in the repo is in English.
- Only `bar_store` writes Parquet files. Others read through DuckDB or ask it on the bus.
- Every order goes through `risk_guard` before `execution` sends it to the bridge.
- Bar appends are idempotent: writing the same bar twice leaves one row.
- Config comes from one TOML file per service plus environment variables for secrets; shared
  reference data lives in `config/market/`.
- Every bus message carries `schema_version`; a change to a message bumps it.
- Each service logs structured lines (JSON) to stdout.

## Resource use
The platform must be as light as possible. Memory, CPU and time are acceptance criteria, like correct data.
It is meant for modest hardware: an old PC, an Android phone running Debian (Linux ARM64) and a small rented
Windows cloud server, where memory and CPU are paid for. NinjaTrader itself needs Windows.
- A service's memory does not grow with the history stored or with how long it has been running. It
  holds only what the current work needs and gives it back when that work ends.
- An idle service uses near zero CPU: it waits for an event or a time, it does not poll in a tight loop.
- Every spec, plan and task that stores, loads or streams data states how its memory, CPU and time are
  measured. The report gives the numbers, and before and after when it changes existing code.
- An automated test covers memory growth wherever a service keeps data between requests.
- Before a merge, such a feature runs once with the real data volume and its peak memory, memory after
  the work, CPU and time are recorded with the evidence of the feature.

## Never
- Never send an order to an account that is not in the configured allowlist. Real accounts stay out
  of the allowlist until the owner adds them by hand.
- Never commit credentials, account ids, or NinjaTrader license data.
- Never use float for prices in contracts or storage.
- Never let two processes write the same file or database.
- Never copy the Dash UI, the parameter search, the Numba backtest kernel or the MT5 bridge from
  `dataframe_trading`.
