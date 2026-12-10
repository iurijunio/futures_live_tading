# Futures live trading

A Python 3.13 `uv` workspace for shared trading code. This skeleton contains the `domain` and
`contracts` packages; service processes are added in later features.

## Requirements

- Python 3.13, as pinned in `.python-version`
- `uv`

## Setup and checks

Run all commands from the repository root:

```sh
uv sync
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

## Layout

- `packages/domain/` - pure trading rules: instruments, price conversion and CME sessions.
- `packages/contracts/` - bus subjects and versioned messages that cross process boundaries.
- `infra/nats/` - local NATS with JetStream configuration.

Prices are `int64` at price x 100 in messages and storage; `domain` converts to and from `Decimal`.
Timestamps are UTC. The CME trading day is computed with `zoneinfo`, so daylight saving is handled
by the time zone database.

## Local bus

See `infra/nats/README.md` for installing `nats-server` and starting the local JetStream server.
