VERDICT: pass
EVIDENCE: %APPDATA%/Python/Python313/Scripts/uv.exe run pytest -q && uv run ruff check . && uv run ruff format --check . && node .flow/lib/cli.mjs check -> 88 passed in 3.28s; All checks passed!; 90 files already formatted; check ok
BLOCKING:
- none
MINOR:
- fixed: recovery.py:46 - `Recovery.run` now treats `OSError`/`ConnectionError` as a failed attempt; `_recovery_done` reports any unexpected task error, so a failed send ends recovery with a gap instead of freezing the subscription.
- fixed: history.py:38-53 with client.py:220-221 - late or unknown history frames return a typed `HistoryIncompleteError` that the client reports with its request id; the connection stays open.
- fixed: live.py:77-80 with client.py:203 - a live-only subscription records its subscribe time as `origin`, and reconnect fetches from it.
- fixed: recovery.py:44-56 - a reported gap keeps the pending start, so a second drop retries after reconnect instead of discarding recoverable bars.
- fixed: client.py:181 - backoff resets to the configured base delay after each successful reconnect.
- fixed: client.py:55-60 - a failed handshake sets `_running` to false, cleans up tasks and raises a typed `BridgeClientError`; a rejected connect is retryable.
- fixed: live.py:110-111 - an older live bar emits a `GapEvent` with its range instead of disappearing silently.
- fixed: client.py:147 - late history errors are reported with their request id; other read-loop errors still have no id in the frame.
- fixed: tests - added per-blocking tests, the loop exception handler in `conftest.py`, and the three review probes (second drop during recovery, live-only drop, no tasks after close); each new test failed before its fix.
- not fixed: messages.py:50-52 - accepting a history chunk over 1000 bars would change the wire contract, which this task forbids.
- not fixed: bars.py:46-49 - unknown symbols cannot be tick-checked without a domain instrument; relaxing it would let corrupt prices through.
- not fixed: plan.md:30-35 - documenting the chosen `subscribed` and `unsubscribe` fields is a docs change, not a bar-loss or latency fix.
SUGGEST:
- Add `uv run pytest packages/bridge_client/tests` to `checks` in `.flow/config.json` so the new conftest guard and the three probes run in every flow check.
