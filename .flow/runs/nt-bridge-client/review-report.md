# Review: nt-bridge wire protocol, client and fake bridge

VERDICT: fail

EVIDENCE: `uv run pytest -q` -> `79 passed in 0.51s`; `uv run ruff check .` -> `All checks passed!`;
`uv run ruff format --check .` -> `89 files already formatted`; `node .flow/lib/cli.mjs check` -> `check ok`.
Failing probes (scripts in `C:\Users\mrRobot\AppData\Local\Temp\flow-nt-bridge-client\`):
`probe_errors.py` -> `Task exception was never retrieved ... BridgeClient._recover ... ConnectionResetError: peer reset`,
`recovering after failed send: True`, `history requests attempted: 0`, `event after live bar: NONE (bar buffered forever)`;
same script -> `reconnect delays after a late reply: [1.0]`, `connection still open: False`;
`probe_live_only.py` -> `recovered subscription start after live-only drop: None`, `history requests: 0`,
`no gap event for the live-only outage`; `probe_recovery_defaults.py` -> `delays: [1.0]`, `history requests: 1`,
`bars: []`, `gaps: [(1735689600000000000, 1735689900000000000, 'bridge is not connected')]`;
`probe_backoff.py` -> `delays across two outages: [0.01, 0.02, 0.04, 0.04]`,
`second connect returned without error, connection: True`, `older bar dropped with no gap event`,
`connect to a closed port raised: ConnectionRefusedError`.

BLOCKING:
- `packages/bridge_client/src/bridge_client/recovery.py:46` - `Recovery.run` catches only `BridgeClientError`, but
  `packages/bridge_client/src/bridge_client/client.py:87` (`connection.send`) raises `OSError`/`ConnectionError` when the
  socket dies between the connection check and the write. The exception escapes `client.py:263`, the `_recover` task dies
  with "Task exception was never retrieved", `subscription.recovering` stays `True` for ever, and every later live bar is
  buffered at `live.py:57-59` and never delivered: no bar, no `GapEvent`, no `BridgeErrorEvent`. A silent hole, which is
  the failure the spec calls the worst. Reproduced by `probe_errors.py`.
- `packages/bridge_client/src/bridge_client/history.py:38-53` with `client.py:220-221` - a late reply to a request the
  caller already abandoned (timeout at `client.py:88`, discard at `client.py:92`) raises `HistoryIncompleteError`, the read
  loop catches it at `client.py:146` and `_connection_lost` drops the whole healthy connection. A slow history transfer
  (provider download, `history_timeout` 5 s) therefore tears down the live stream and starts a reconnect:
  probe showed `reconnect delays: [1.0]`, `connection still open: False`. A late or unknown `request_id` should be ignored
  and reported, not kill the socket.
- `packages/bridge_client/src/bridge_client/live.py:77-80` with `client.py:203` - after a drop, `next_start` returns
  `None` when no bar was delivered yet, so `_restore_subscriptions` sets no recovery start and `_handle_subscribed`
  (`client.py:246`) does nothing: a subscription made without `since` loses the whole outage window with no history
  request and no gap, breaking AC16 ("the client recovers from a drop ... missed bars are fetched"). The subscription's
  own start time is never recorded as the fallback. Reproduced by `probe_live_only.py`.

MINOR:
- `recovery.py:44-56` with `client.py:17-18` - a second drop during recovery reports the whole range as a gap and
  delivers nothing, even though the bars become available one second later: 2 retries x 0.25 s give up before the
  1 s reconnect, and `live.py:103` then clears `start`, so it is never retried. Spec-conforming (AC17) but recoverable
  data is thrown away; tie the retry to the reconnection instead of a fixed window.
- `client.py:181` - `_retry_delay` is never reset after a successful reconnect: `[0.01, 0.02, 0.04]` then the next
  outage starts at `0.04`; over a day of sporadic drops the delay creeps to `reconnect_max_delay` (30 s).
- `client.py:55-60` - `_running` stays `True` when the handshake fails, so a rejected client silently retries for ever and
  a second `connect()` returns immediately before any `welcome` (probe: `second connect returned without error`).
  A refused port also raises raw `ConnectionRefusedError`, not a typed `BridgeClientError`.
- `live.py:110-111` - an out-of-order live bar (`ts <= last_ts`) is dropped with no gap event (probe: `older bar dropped
  with no gap event`); a misbehaving bridge hides a hole this way.
- `client.py:147` - errors caught in the read loop are emitted with `request_id=None`, losing the id the bridge sent
  (probe showed `request_id=None` for a failure on request 1).
- `packages/contracts/src/contracts/bridge/messages.py:50-52` - a `history_chunk` with more than the planned 1000 bars is
  accepted; only the fake respects the cap.
- `packages/contracts/src/contracts/bars.py:46-49` - `validate_bar` rejects any symbol missing from `domain.instruments`,
  stricter than the spec (off-tick price and incoherent OHLC are the stated errors), so a new contract cannot reach the
  client until the domain lists it.
- Tests missing for: a second drop during the backfill, task and socket cleanup after `close()`, backoff reset, and
  reconnection of a live-only subscription (the three blocking findings above would all have been caught).
- `docs/features/002-nt-bridge/plan.md:30-35` - the plan fixes no fields for `subscribed` and `unsubscribe`; the code
  chose `request_id, symbol, expiry` and `symbol, expiry` (no `request_id`). Recorded only in code and fixtures, so the
  C# side has nothing to read but the fixtures.

SUGGEST:
- Add a `conftest.py` fixture that installs a loop exception handler failing the test on "Task exception was never
  retrieved" (and on unclosed transports): it would have caught the first blocking defect, and it is the cheapest guard
  against silent task death in later features.
- Add the three probes as tests (`second drop during recovery`, `live-only reconnect fetches from the subscribe time`,
  `asyncio.all_tasks()` empty after `close()`), and register them under `checks` so the implementer cannot regress them.

Not verified (no web access, nothing else to read locally): the C# side does not exist yet, so the fixtures are matched
only by Python; the real bridge is not exercised here. All checks were run with
`%APPDATA%\Python\Python313\Scripts\uv.exe` because `uv` is not on PATH, as the project notes say.
