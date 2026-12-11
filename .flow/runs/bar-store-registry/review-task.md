# Review: bar-store-registry (task 002-registry-migration)

Review the uncommitted changes in this checkout (`git diff` plus untracked files) against the task
`docs/features/004-bar-store/tasks/002-registry-migration.md`, the spec
`docs/features/004-bar-store/spec.md` (section "No instrument in code") and `docs/constitution.md`.
Ignore the untracked `.flow/` files. Report blocking and minor problems separately, with evidence
from commands you ran.

Check in particular:
- The bridge wire protocol, message fields and `schema_version` are unchanged (compare the fixtures
  in `packages/contracts/fixtures/bridge/` and the message structs with `git diff`).
- `bridge_client` behaviour is unchanged; only the source of instrument facts moved. The registry is
  loaded once, not per message.
- No test coverage was lost: the suite went from 129 to 124 tests. Every assertion of the deleted
  `test_instruments.py` and `test_sessions.py` exists in the new tests (tick grid, unknown symbol,
  trading day around the break, weekend, DST).
- No import of `domain.instruments` or `domain.sessions` remains anywhere, including `scripts/`.
- The symbol scan covers `domain`, `contracts` and `services/`, ignores only `config/market/` and
  tests, and a test proves it fails on an injected symbol.
- Code standard: `.flow/code-standards.md` (sizes, no swallowed errors, folder per subject).

Run: `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` (uv may be at
`%APPDATA%/Python/Python313/Scripts/uv.exe`).
