# Task: registry replaces the instruments dict

## Goal
Bar validation and the bridge client use the registry from task 001, and the old fixed
`INSTRUMENTS` dict and `sessions.py` are gone, covering AC17 of
`docs/features/004-bar-store/spec.md`.

## Files
- `packages/contracts/src/contracts/bars.py` - `validate_bar(bar, registry)`, `encode_bar` and
  `decode_bar` take the registry.
- `packages/contracts/src/contracts/bridge/messages.py`, `frames.py` - pass the registry through.
- `packages/bridge_client/src/bridge_client/` - `config.py` loads the registry once from
  `config/market/` through `contracts.reference`; `client.py`, `history.py`, `live.py`,
  `recovery.py`, `fake.py` use it.
- Their tests and `scripts/bridge_check/` if they import what changes.
- Delete `packages/domain/src/domain/instruments.py` and `sessions.py`; move their tests into the
  registry and calendar tests; update `domain/__init__.py`.
- A pytest that scans the source of `domain`, `contracts` and `services/` for registry symbols and
  fails if one appears outside `config/market/` and tests.

## Limits
- Do not change the bridge wire protocol, message fields or `schema_version`.
- Behaviour of the bridge client stays the same; only where the instrument facts come from changes.

## Done when
- `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` pass.
- No import of `domain.instruments` or `domain.sessions` remains.
- The symbol scan passes, and fails when a symbol string is added to a source file (shown in a test).
