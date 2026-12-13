# Review: test-gates (bugfix)

Review the uncommitted changes in this checkout (`git diff` plus untracked files) against
`.flow/runs/test-gates/implement-task.md` and `.flow/code-standards.md`. Ignore `.flow/` files.
Report blocking and minor problems separately, with evidence from commands you ran.

Check in particular:
- No test was weakened: every split or rewritten test still proves the same thing; no assertion
  dropped or loosened; benchmarks keep their limits.
- `slow` is excluded by default through `addopts`, `-m slow` selects exactly the four benchmarks, and
  CI runs both steps on Ubuntu and Windows.
- The heartbeat tests wait on a condition with a deadline, not a fixed sleep; run
  `test_client_connection.py` at least 20 times in a row.
- The function-size check: correct line count (decorators, docstrings, nested functions), covers
  `bridge`, `scripts`, `packages`, `services`, runs in pytest, and the four split functions keep
  behaviour (their tests pass unchanged).
- `uv run pytest` under 30 s; `uv run pytest -m slow`, `ruff check`, `ruff format --check` pass.
