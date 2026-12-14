# AC18 runbook: history-backfill against the real NT8 bridge and bar_store

The owner runs this once on Windows with NinjaTrader 8 open and the AddOn loaded. Every command runs in PowerShell
from the repo root. If `uv` is not on PATH, use `& "$env:APPDATA\Python\Python313\Scripts\uv.exe"` in its place.

## Before
- `uv sync`
- In each terminal that talks to the bridge (2 and 4): `$env:NT_BRIDGE_TOKEN = "<token>"`

## Terminals
1. NATS: `nats-server -c infra/nats/nats.conf`
2. Bridge check, left connected: `uv run python scripts/check_bridge.py --symbol MNQ --live-seconds 900`.
   Leave it waiting in the live-bar check. It prints the session day and expiry it uses.
3. Store: `uv run --package bar_store python -m bar_store.main`
4. Service, started while terminal 2 is still connected: `uv run python -m history_backfill.main`

## Check
Wait until terminal 4 logs `day_final` with `final` or `final_with_gaps` for a closed MNQ day. Then:

```powershell
uv run python scripts/backfill_status.py --symbol MNQ --expiry <expiry> --from <first day> --to <last day>
```

It prints one `YYYY-MM-DD <status>` line per day. It exits 2 with `error: NATS is unreachable` if terminal 1 is down.

## What to copy into `evidence.md` (same folder)
- The `PASS ...` lines from terminal 2.
- The `day_final` JSON lines from terminal 4 for MNQ.
- The status lines from `backfill_status.py`.
- One line saying terminal 2 stayed connected while terminal 4 fetched (two bridge clients at once).
