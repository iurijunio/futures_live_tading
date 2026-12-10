# Task: wire protocol

## Goal
Define the bridge protocol and bar message v2 in `packages/contracts`, as in the "Contracts" section
of `docs/features/002-nt-bridge/plan.md`.

## Files
- `packages/contracts/src/contracts/bars.py` - v2 with `expiry` and `source`.
- `packages/contracts/src/contracts/bridge/` - framing, message structs, error codes.
- `packages/contracts/fixtures/bridge/*.json` - one sample per message type.
- `packages/contracts/tests/`.

## Limits
- No sockets or other I/O in the package code.
- No new dependencies.

## Done when
- `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` pass.
- Tests cover: every fixture round-trips; partial and joined frames; a frame over 1 MiB, an unknown
  type and an unknown version raise typed errors; an incoherent OHLC or off-tick price is rejected.
