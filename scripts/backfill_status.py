from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Callable, Sequence
from datetime import date
from pathlib import Path
from time import time_ns
from typing import Protocol

from contracts.bar_store import ContractKey, StatusReport
from contracts.reference import ReferenceData, load_reference
from history_backfill.dependencies import DEPENDENCY_ERRORS
from history_backfill.store import NatsBus, StoreClient

DEFAULT_NATS_URL = "nats://localhost:4222"  # static-ok: documented local default, overridden by --nats-url
REQUEST_TIMEOUT = 30.0
CONNECT_TIMEOUT = 5.0
MARKET_DIR = Path(__file__).resolve().parents[1] / "config" / "market"


async def _quiet_nats_error(_error: Exception) -> None:
    return None


CONNECT_OPTIONS: dict[str, object] = {
    "error_cb": _quiet_nats_error,
    "max_reconnect_attempts": 1,
    "reconnect_time_wait": 0,
    "connect_timeout": 1,
}


class BusLike(Protocol):
    async def connect(self, **options: object) -> None: ...

    async def close(self) -> None: ...

    async def request(self, subject: str, payload: bytes) -> bytes: ...


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Print bar_store day statuses for one contract")
    parser.add_argument("--symbol", required=True, help="futures root symbol from the registry")
    parser.add_argument("--expiry", required=True, help="contract expiry YYYY-MM")
    parser.add_argument(
        "--from", dest="first", required=True, type=date.fromisoformat, help="first day YYYY-MM-DD"
    )
    parser.add_argument(
        "--to", dest="last", required=True, type=date.fromisoformat, help="last day YYYY-MM-DD"
    )
    parser.add_argument("--nats-url", default=DEFAULT_NATS_URL, help="NATS endpoint")
    return parser.parse_args(argv)


async def dump_status(
    bus: BusLike,
    reference: ReferenceData,
    args: argparse.Namespace,
    clock: Callable[[], int],
) -> None:
    report = await StoreClient(bus, reference.registry).status(
        StatusReport(
            1,
            ContractKey(args.symbol, args.expiry),
            args.first.isoformat(),
            args.last.isoformat(),
            clock(),
        )
    )
    for day in report.days:
        print(f"{day.trade_date} {day.status.value}")


async def run(
    args: argparse.Namespace,
    *,
    bus_factory: Callable[[str, float], BusLike] = NatsBus,
    market_dir: Path = MARKET_DIR,
    clock: Callable[[], int] = time_ns,
) -> int:
    reference = load_reference(market_dir)
    bus = bus_factory(args.nats_url, REQUEST_TIMEOUT)
    try:
        await asyncio.wait_for(bus.connect(**CONNECT_OPTIONS), timeout=CONNECT_TIMEOUT)
        await dump_status(bus, reference, args, clock)
    except DEPENDENCY_ERRORS as exc:
        print(f"error: NATS is unreachable: {exc}", file=sys.stderr)
        return 2
    finally:
        await bus.close()
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    return asyncio.run(run(parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())
