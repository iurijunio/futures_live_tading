# Bugfix: test gates

## Goal
Make the default test run fast and stable, and check the function-size rule automatically.

1. Slow benchmarks out of the default run. Every benchmark test (write benchmark, read benchmark,
   350,000-bar rules benchmark, status benchmark) gets the `slow` marker. Root `pyproject.toml`:
   `addopts` excludes `slow` by default; the marker text says so. CI (`.github/workflows/ci.yml`)
   adds a separate step `uv run pytest -m slow` on both OSes after the normal run. Any other test over
   2 s in `uv run pytest --durations=10` is made faster without weakening what it proves, or listed in
   the report with the reason it stays.
2. Flaky heartbeat test: `packages/bridge_client/tests/test_client_connection.py::
   test_echoed_heartbeats_keep_the_connection_open` fails about 1 run in 4 on Windows. Make it wait
   for a condition (heartbeats received, with a generous deadline) instead of a fixed 0.04 s sleep, and
   keep the assertion that no reconnect happened. Prove it with 30 consecutive passes of that file.
   Look for the same fixed-sleep pattern in the other `bridge_client` tests and fix it the same way.
3. Function-size check: `scripts/check_static.py` reports every function or method longer than 40
   lines (`.flow/code-standards.md`), using the stdlib `ast` module, in `bridge`, `scripts`,
   `packages` and `services` (`services` is missing from today's scan; add it for every existing rule).
   Tests are included in the 40-line rule. A pytest test runs the check over the repo and fails on any
   finding, so CI and the flow checks enforce it. Fix any existing violation by splitting the function.

## Files
Root `pyproject.toml`, `.github/workflows/ci.yml`, `scripts/check_static.py` and its test,
`packages/bridge_client/tests/`, the four benchmark test files, and any file split to meet the
40-line rule.

## Limits
- No change to product behaviour; tests keep proving the same things.
- Follow `.flow/code-standards.md`.

## Done when
- `uv run pytest` passes in under 30 s; `uv run pytest -m slow` passes; `uv run ruff check .` and
  `uv run ruff format --check .` pass. Report the times of both runs.
- 30 consecutive passes of `test_client_connection.py` (report the command and result).
- The static check reports no function over 40 lines.
