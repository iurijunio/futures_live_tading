# Task: check script

## Goal
`scripts/check_bridge.py` runs every check in AC21 against a running AddOn and prints pass or fail
per item.

## Files
- `scripts/check_bridge.py` (and a folder under `scripts/` if it passes 200 lines).

## Limits
- Uses `bridge_client`; does not parse frames itself.
- Token and address come from environment variables.

## Done when
- Run against the fake bridge, it completes and reports each item.
- Items that need a manual action (disconnect NinjaTrader, wait for the daily break) print the
  instruction and have their own flag, so they can run separately.
- Differences between live and history bars are listed one per line.
