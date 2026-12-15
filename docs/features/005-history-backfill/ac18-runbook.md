# Real test of history-backfill (AC18)

Goal: check that the service downloads real history from NinjaTrader, stores it, and marks finished days as final.

## You need
- NinjaTrader 8 open, with the bridge AddOn on.
- The bridge token from `Documents\NinjaTrader 8\bridge-addon.json`.
- `nats-server` installed (version 2.15.3).

## One client at a time
The AddOn serves one client at a time. When a second client connects, the AddOn closes the first one.
So `check_bridge` and the service must never be connected to the AddOn at the same time.
Run `check_bridge` first and alone, wait until it exits, and only then start the services.

## Steps
Open four PowerShell windows in the project folder. In windows 2 and 4, first set the token:
`$env:NT_BRIDGE_TOKEN = "<token>"`

1. Window 1, the message bus: `nats-server -c infra/nats/nats.conf`
2. Window 2, the bridge check. Run it alone and wait for it to exit (it takes about 15 minutes with `--live-seconds 900`): `uv run python scripts/check_bridge.py --symbol MNQ --live-seconds 900`
3. Only after window 2 has exited, window 3, the bar storage: `uv run --package bar_store python -m bar_store.main`
4. Window 4, the service: `uv run python -m history_backfill.main`

## How to know it worked
- Window 2 prints `PASS` lines and no `FAIL`.
- Window 4 prints `day_final` lines for recent MNQ days.
- When the initial load ends or stops, window 4 prints one `contract_summary` line per contract:
  `days_with_bars`, `bars`, `first_day`, `last_day` and `days_not_final`. Read the MNQ lines there.

Close the windows with Ctrl+C when done.
