import argparse
import asyncio
import os
from datetime import date, timedelta

from bridge_client import BridgeClient, ClientConfig, FakeBridge

try:
    from bridge_check import data
    from bridge_check.runner import Checker, CheckOptions, Reporter, fake_config
except ImportError:  # pytest imports these modules as scripts.bridge_check.*
    from scripts.bridge_check import data
    from scripts.bridge_check.runner import Checker, CheckOptions, Reporter, fake_config


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Check AC21 against the NinjaTrader bridge")
    parser.add_argument("--fake", action="store_true", help="use the in-process fake bridge")
    parser.add_argument("--manual-reconnect", action="store_true", help="run only the reconnect item")
    parser.add_argument("--manual-daily-break", action="store_true", help="run only the last-bar item")
    parser.add_argument("--day", type=date.fromisoformat, help="session day YYYY-MM-DD")
    parser.add_argument("--symbol", required=True, help="futures root symbol")
    parser.add_argument("--expiry", help="contract expiry YYYY-MM; derived from --day when absent")
    parser.add_argument("--roll-start", type=date.fromisoformat, help="first day of a pre-roll price window")
    parser.add_argument("--live-seconds", type=float, default=60.0, help="how long to wait for a live bar")
    return parser.parse_args()


async def main(args: argparse.Namespace) -> int:
    print("check_bridge must run alone: the AddOn serves one client, so no service may be connected.")
    day = args.day or data.last_completed_session()
    expiry = args.expiry or data.front_expiry(day)
    roll = args.roll_start or (day - timedelta(days=40) if args.fake else None)
    check_data = data.build(day, args.symbol.upper(), expiry, roll)
    host = os.environ.get("NT_BRIDGE_HOST", "127.0.0.1")  # static-ok: local default, overridden by env
    token = "test-token" if args.fake else os.environ.get("NT_BRIDGE_TOKEN", "")
    port = 0 if args.fake else int(os.environ.get("NT_BRIDGE_PORT", "9090"))
    if not args.fake and not token:
        print("FAIL configuration: set NT_BRIDGE_TOKEN")
        return 2
    bridge = None
    if args.fake:
        bridge = FakeBridge(fake_config(token, check_data))
        port = await bridge.start(host, 0)
    config = ClientConfig(
        token=token,
        host=host,
        port=port,
        connect_timeout=5.0,
        history_timeout=35.0,
        reconnect_base_delay=0.1,
    )
    reporter = Reporter()
    checker = Checker(
        BridgeClient(config), reporter, CheckOptions(args.fake, token, check_data, args.live_seconds)
    )
    try:
        await checker.run(args.manual_reconnect, args.manual_daily_break)
    finally:
        await checker.close()
        if bridge is not None:
            await bridge.stop()
    return 0 if reporter.report() else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(parse_args())))
