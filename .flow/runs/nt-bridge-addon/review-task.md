# Review: NinjaTrader AddOn and check script

Review the uncommitted changes in this feature worktree (`bridge/`, `scripts/`) against
`docs/features/002-nt-bridge/tasks/004-addon-server.md`, `005-addon-market-data.md`,
`006-check-script.md`, the spec, the plan's "Contracts" section and
`docs/research/nt8-probe-results.md`.

No web search is available; use local files only and list what you could not verify. If you need a
fact you cannot find, ask the coordinator. Never copy anything into NinjaTrader folders or start it.

This code runs inside the owner's trading platform. Check in particular:
- No order or account code. Listener on 127.0.0.1 by default; other addresses require a token; the
  token is never logged.
- It compiles against the installed NinjaTrader DLLs (show command and output).
- No exception can escape into NinjaTrader and no NinjaTrader thread is blocked by socket or file
  I/O. Listener, threads, timers and BarsRequests are released on Terminated.
- JSON field names and types match `packages/contracts` exactly, for every message. Prove it with
  the shared fixtures if possible.
- Bar rules: UTC open time converted in one place; do-not-merge, Last, ETH hours, provider lookup;
  forming bars and bars ahead of data time never sent; closes on the next tick or 1 s after data
  time; no-value prices discarded; history cut to range; disconnected history is a typed error;
  simulated and playback feeds refused by provider type.
- Concurrency: ticks, timer, connection events and several requests at once; bounded send queue.
- `scripts/` runs against the fake bridge; `uv run pytest`, ruff check and format check pass.

Report blocking problems and minor ones separately, with EVIDENCE.
