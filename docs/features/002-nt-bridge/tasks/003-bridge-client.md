# Task: bridge client and fake bridge

## Goal
A new package `packages/bridge_client` with an asyncio client for the bridge and a fake bridge for
tests, covering the client side of AC1-AC19 in `docs/features/002-nt-bridge/spec.md`.

## Files
- `packages/bridge_client/` - `pyproject.toml`, `src/bridge_client/` (connection, history, live,
  recovery, fake), `tests/`.
- `pyproject.toml` - add the package to the workspace and test paths.
- `docs/constitution.md` - one line under Architecture describing the package.

## Limits
- Only the standard library plus `contracts` and `domain`.
- Do not change the protocol; report a problem with it instead.

## Done when
- `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` pass.
- Tests cover: bad token; heartbeat timeout; reconnect with growing delays and restored
  subscriptions; a transfer with a missing end marker or wrong count; empty range versus error; a
  bar closing during recovery; failed and short recovery reporting the gap; "since" after restart;
  no duplicates and time order; `close_delay_ms` and `late_tick`
  reach the caller. The client adds no buffering or delay to a live bar outside recovery.
- Tests do not sleep for real heartbeat intervals; intervals are configurable.
