# Review: history-backfill run 1

## Goal
Review the uncommitted changes in the current checkout (branch `feature/history-backfill`) against
`docs/features/005-history-backfill/tasks/001-alert-contract.md` and `002-service-base.md`, the
spec and `plan.md` of feature 005, `docs/constitution.md` and `.flow/code-standards.md`.

## Check
- Every "Done when" item of both tasks has a test that would fail without the code.
- `services/history_backfill` imports only `domain`, `contracts`, `bridge_client` and pinned
  third-party packages; nothing from `bar_store`.
- `DayFetcher` reports complete and connected only on an error-free reply, retries with injected
  sleep, and gives up after the configured tries.
- Status paging asks again from the day after the last one answered.
- No instrument symbol or time of day in code outside tests and fixtures; no secret in the TOML.
- File, function and parameter limits of the code standard.

## Limits
- Do not change code. Do not commit.

## Done when
- The report lists blocking and minor items with file:line, and the output of `uv run pytest`,
  `uv run ruff check .` and `uv run ruff format --check .` you ran, as EVIDENCE.
