# Review: nt-bridge wire protocol, client and fake bridge

Review the uncommitted changes in this feature worktree against
`docs/features/002-nt-bridge/tasks/002-wire-protocol.md`, `003-bridge-client.md`, the spec and the
"Contracts" section of the plan.

No web search is available; use local files only and list what you could not verify.

The owner needs a bar base with no silent holes and minimal live latency. Check in particular, with
probes of your own against the fake bridge, not only the existing tests:
- Recovery (AC16, AC17): a bar closing during backfill, a second drop during recovery, a failed or
  short history reply, restart with "since". No bar lost, duplicated or out of order without a
  reported gap.
- A transfer without `history_end` or with a wrong count fails; empty range differs from error.
- Heartbeat timeout and reconnect backoff; a quiet market keeps the connection; no leaked tasks or
  sockets after close.
- Live bars are delivered with no added delay outside recovery.
- Errors are not swallowed; a failing caller callback does not kill the connection silently.
- Message field names match the plan; fixtures cover every message type.
- `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .`.

Report blocking problems and minor ones separately, with EVIDENCE.
