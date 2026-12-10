# Fix: bridge client review

Fix the 3 blocking items in
`C:/Users/mrRobot/Documents/Neturna/futures_live_tading/.flow/runs/nt-bridge-client/review-report.md`
(`recovery.py:46`, `history.py:38-53` with `client.py:220-221`, `live.py:77-80` with
`client.py:203`). Read each one in full there.

- Add a test for each that fails before the fix, including the reviewer's three suggested probes.
- Make a test fail on "Task exception was never retrieved" (a `conftest.py` loop exception handler).
- The rule behind all of them: no bar is lost, duplicated or out of order without a reported gap,
  and a background failure is never silent.
- Fix a minor item only if it can lose or corrupt a bar, or delay a live bar.
- Do not change the protocol.

## Done when
- `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` pass.
