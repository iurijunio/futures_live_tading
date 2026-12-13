# Task: history_backfill service base

## Goal
Create `services/history_backfill` with config, logging, the store client over an injectable bus and
the `DayFetcher` with retries, as in `docs/features/005-history-backfill/plan.md` (Run 1, "Contracts"
and "Tests"); read the spec's "What" and "Failures" sections.

## Files
- `services/history_backfill/pyproject.toml`, `history_backfill.toml`, `README.md`.
- `src/history_backfill/config.py`, `logging.py`, `store/`, `fetch/`.
- Root `pyproject.toml` (dependency and `[tool.uv.sources]` entry) and `uv.lock`.
- Tests under `services/history_backfill/tests/` mirroring the folders, with a scripted fake store
  on a fake bus and `bridge_client.FakeBridge`.

## Limits
- Do not import `bar_store` (code or tests). Do not change `bridge_client`, the AddOn or `bar_store`.
- Bridge token only from `NT_BRIDGE_TOKEN`; no secret in the TOML.
- Sleep and clock are injected; no test waits real seconds.
- No main loop, scheduling or final-mark logic yet (tasks 003-005).

## Done when
- `uv sync --locked`, `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` pass.
- Tests cover: config defaults and invalid values naming the key; missing token; `StoreClient.write`,
  `mark_final` and `status` encoding and decoding, including a status reply that stops early and is
  asked again from the next day; `StoreError` surfaced with its code; `DayFetcher` retrying on
  empty, error, missing end, wrong count, timeout and lost connection with growing waits, giving up
  after the configured tries, and reporting complete and connected only on an error-free reply;
  JSON log lines.
