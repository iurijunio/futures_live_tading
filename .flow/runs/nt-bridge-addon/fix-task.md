# Fix: AddOn and check script review

Fix all 12 blocking items and the static-value findings in
`C:/Users/user/Documents/Neturna/futures_live_tading/.flow/runs/nt-bridge-addon/review-report.md`.
Read the report in full.

Order of importance:
1. Anything that can send a wrong or forming bar, or lose one without telling (forming bar from
   history, AC13 minutes not observed from the start, no-value price).
2. Anything that can crash, block or leak inside NinjaTrader (escaping exceptions, unsynchronized
   state, Terminated not releasing).
3. Anything that can hang or drop a request without a typed error.
4. The check script: it runs every item and reports each one, even after a failure.
5. No fixed contract expiry or dates: derive them from the current date or take them as arguments.
6. No absolute path with a user name in any tracked file under `bridge/`, `scripts/`, `packages/`,
   `docs/` or the root (`git grep -n -i user`). Use `%USERPROFILE%`, `Documents/...` or relative
   paths. Do not edit `docs/memory.md` or anything under `.flow/`.

Add a test wherever the behaviour is reachable from Python. Minor items only if they touch point 1
or 2.

## Done when
- The AddOn compiles with no errors (show the command and output).
- `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` pass.
- The check script against the fake bridge reports every item.
- `git grep -n -i user -- bridge scripts packages docs ':!docs/memory.md'` prints nothing.
- Your report lists each of the 12 items and how it was fixed.
