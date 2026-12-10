import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

try:
    from bridge_check import data
except ImportError:  # pytest imports this module as scripts.bridge_check.runner
    from scripts.bridge_check import data
from bridge_client import BarEvent, BridgeClient, BridgeClientError, ClientConfig, FakeBridge, FakeConfig
from contracts.bridge import PROTOCOL_VERSION, Bar

FIELDS = ("open", "high", "low", "close", "volume")
ITEMS = (
    "authentication",
    "chunked_history",
    "raw_prices_before_roll",
    "bars_outside_0930_1600_et",
    "session_open_utc",
    "last_bar_before_break",
    "reconnect",
    "live_equals_history",
)
MAX_CHUNK_BARS = 1000
SECOND_CONNECTION = 2
LIVE_BARS_COMPARED = 3


@dataclass(frozen=True, slots=True)
class CheckOptions:
    fake: bool
    token: str
    data: data.CheckData
    live_seconds: float


@dataclass(frozen=True, slots=True)
class CheckResult:
    status: str
    detail: str


class Reporter:
    def __init__(self) -> None:
        self.results: dict[str, CheckResult] = {name: CheckResult("SKIP", "not run") for name in ITEMS}

    def add(self, name: str, passed: bool, detail: str) -> None:
        self.results[name] = CheckResult("PASS" if passed else "FAIL", detail)

    def skip(self, name: str, detail: str) -> None:
        self.results[name] = CheckResult("SKIP", detail)

    def report(self) -> bool:
        for name in ITEMS:
            result = self.results[name]
            print(f"{result.status} {name}: {result.detail}")
        return all(result.status != "FAIL" for result in self.results.values())


class Checker:
    def __init__(self, client: BridgeClient, reporter: Reporter, options: CheckOptions) -> None:
        self.client = client
        self.reporter = reporter
        self.fake = options.fake
        self.token = options.token
        self.data = options.data
        self.live_seconds = options.live_seconds
        self.extra_bridges: list[FakeBridge] = []

    async def run(self, manual_reconnect: bool, manual_daily_break: bool) -> None:
        if not await self.auth():
            return
        if manual_reconnect:
            await self.run_item("reconnect", self.manual_reconnect)
            return
        if manual_daily_break:
            await self.run_item("last_bar_before_break", self.manual_daily_break)
            return
        for name, action in (
            ("chunked_history", self.chunked_history),
            ("raw_prices_before_roll", self.raw_prices),
            ("bars_outside_0930_1600_et", self.outside_rth),
            ("session_open_utc", self.session_open),
            ("last_bar_before_break", self.last_bar_before_break),
            ("reconnect", self.reconnect),
            ("live_equals_history", self.live_matches_history),
        ):
            await self.run_item(name, action)

    async def close(self) -> None:
        await self.client.close()
        for bridge in self.extra_bridges:
            await bridge.stop()

    async def run_item(self, name: str, action: Callable[[], Awaitable[None]]) -> None:
        try:
            await action()
        except Exception as exc:  # noqa: BLE001 - a check must report every later item
            self.reporter.add(name, False, f"error: {exc}")

    async def auth(self) -> bool:
        try:
            await self.client.connect()
        except (OSError, BridgeClientError) as exc:
            self.reporter.add("authentication", False, str(exc))
            return False
        self.reporter.add("authentication", True, "hello accepted and welcome received")
        return True

    async def chunked_history(self) -> None:
        start = data.utc_midnight(self.data.day)
        bars = await self.fetch(start, start + timedelta(hours=24))
        ordered = tuple(bars) == tuple(sorted(bars, key=lambda bar: bar.ts))
        chunks = self.client.last_history_chunk_count
        expected_chunks = (len(bars) + MAX_CHUNK_BARS - 1) // MAX_CHUNK_BARS
        enough = not self.fake or len(bars) > MAX_CHUNK_BARS
        passed = bool(bars) and ordered and enough and chunks == expected_chunks
        self.reporter.add(
            "chunked_history",
            passed,
            f"{len(bars)} bars, {chunks} chunks, expected {expected_chunks}, time order={ordered}",
        )

    async def raw_prices(self) -> None:
        if self.data.roll_start is None or not self.data.expected_roll:
            self.reporter.skip("raw_prices_before_roll", "pass --roll-start with a pre-roll window")
            return
        bars = await self.fetch(self.data.roll_start, self.data.roll_end)
        if not self.fake:
            self.reporter.skip("raw_prices_before_roll", manual_price_check(bars))
            return
        equal = equal_fields(bars, self.data.expected_roll)
        self.reporter.add(
            "raw_prices_before_roll",
            equal,
            "all prices equal the unadjusted contract series"
            if equal
            else differences(bars, self.data.expected_roll),
        )

    async def outside_rth(self) -> None:
        bars = await self.fetch(
            self.data.outside_early - timedelta(hours=1), self.data.outside_late + timedelta(hours=1)
        )
        early = count_around(bars, self.data.outside_early)
        late = count_around(bars, self.data.outside_late)
        self.reporter.add(
            "bars_outside_0930_1600_et",
            early > 0 and late > 0,
            f"bars within 30 min of 08:30 ET={early}, of 16:30 ET={late}",
        )

    async def session_open(self) -> None:
        first = await self.fetch(
            self.data.session_open - timedelta(hours=1), self.data.session_open + timedelta(hours=1)
        )
        second = await self.fetch(
            self.data.other_session_open - timedelta(hours=1),
            self.data.other_session_open + timedelta(hours=1),
            self.data.other_expiry,
        )
        first_ok = any(bar.ts == data.ns(self.data.session_open) for bar in first)
        second_ok = any(bar.ts == data.ns(self.data.other_session_open) for bar in second)
        self.reporter.add(
            "session_open_utc",
            first_ok and second_ok,
            f"18:00 ET -> {hour(self.data.session_open)} UTC and {hour(self.data.other_session_open)} UTC",
        )

    async def last_bar_before_break(self) -> None:
        first = await self.break_check(self.data.last_break, self.data.expiry)
        second = await self.break_check(self.data.other_last_break, self.data.other_expiry)
        self.reporter.add(
            "last_bar_before_break",
            first and second,
            f"{self.data.day}={first}, {self.data.other_day}={second}",
        )

    async def break_check(self, last: datetime, expiry: str) -> bool:
        closed = last + timedelta(minutes=1)
        bars = await self.fetch(last - timedelta(hours=1), closed + timedelta(hours=1), expiry)
        times = {bar.ts for bar in bars}
        found = data.ns(last) in times
        gap = not any(data.ns(closed) <= bar.ts < data.ns(closed + timedelta(hours=1)) for bar in bars)
        return found and gap

    async def reconnect(self) -> None:
        if not self.fake:
            self.reporter.skip("reconnect", "run --manual-reconnect and restart the AddOn")
            return
        history = data.history_by_contract(self.data)
        bridge = FakeBridge(FakeConfig(token=self.token, disconnect_after=1, history=history))
        port = await bridge.start()
        self.extra_bridges.append(bridge)
        config = ClientConfig(
            token=self.token,
            host="127.0.0.1",
            port=port,
            reconnect_base_delay=0.05,
            connect_timeout=2,
            history_timeout=5,
        )
        client = BridgeClient(config)
        try:
            await client.connect()

            def reconnected() -> bool:
                return len(bridge.connections) >= SECOND_CONNECTION and bool(client.reconnect_delays)

            await wait_for(reconnected, 5)
            bars = await client.history(
                self.data.symbol,
                self.data.expiry,
                data.ns(self.data.roll_start or self.data.session_open),
                data.ns(self.data.roll_end or self.data.session_open + timedelta(hours=1)),
            )
            self.reporter.add(
                "reconnect",
                bool(bars),
                f"{len(bridge.connections)} connections, {len(bars)} bars after reconnect",
            )
        finally:
            await client.close()

    async def live_matches_history(self) -> None:
        drain(self.client)
        await self.client.subscribe(self.data.symbol, self.data.expiry)
        events = await collect_bars(self.client, LIVE_BARS_COMPARED, self.live_seconds)
        await self.client.unsubscribe(self.data.symbol, self.data.expiry)
        if not events:
            self.reporter.add(
                "live_equals_history",
                False,
                f"no live bar in {self.live_seconds:.0f} s (a delayed feed needs about 15 min)",
            )
            return
        first = datetime.fromtimestamp(events[0].bar.ts / 1e9, tz=UTC) - timedelta(minutes=1)
        last = datetime.fromtimestamp(events[-1].bar.ts / 1e9, tz=UTC) + timedelta(minutes=2)
        history = await self.fetch(first, last)
        diffs = compare(events, history)
        self.reporter.add(
            "live_equals_history",
            not diffs,
            f"{len(events)} live bars, {len(history)} history bars" + diff_lines(diffs),
        )

    async def manual_reconnect(self) -> None:
        print("INSTRUCTION: recompile the AddOn or restart NinjaTrader, then press Enter.")
        await asyncio.to_thread(input)
        await wait_for(lambda: bool(self.client.reconnect_delays), 60)
        bars = await self.fetch(self.data.outside_early, self.data.outside_late)
        self.reporter.add("reconnect", bool(bars), f"{len(bars)} bars after the reconnect")

    async def manual_daily_break(self) -> None:
        print("INSTRUCTION: wait for the last bar before the 17:00 ET break, then press Enter.")
        await asyncio.to_thread(input)
        await self.last_bar_before_break()

    async def fetch(self, start: datetime, end: datetime, expiry: str | None = None) -> tuple[object, ...]:
        contract = expiry or self.data.expiry
        return await self.client.history(self.data.symbol, contract, data.ns(start), data.ns(end))


def hour(moment: datetime) -> int:
    return moment.astimezone(data.NEW_YORK).astimezone(UTC).hour


def diff_lines(diffs: list[str]) -> str:
    return "\n" + "\n".join(f"DIFF {diff}" for diff in diffs) if diffs else ""


def drain(client: BridgeClient) -> None:
    while not client.events.empty():
        client.events.get_nowait()


async def collect_bars(client: BridgeClient, count: int, timeout: float) -> list[BarEvent]:
    events: list[BarEvent] = []
    deadline = asyncio.get_running_loop().time() + timeout
    while len(events) < count:
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            break
        try:
            event = await asyncio.wait_for(client.events.get(), remaining)
        except TimeoutError:  # swallow: the caller reports how many bars arrived in time
            break
        if isinstance(event, BarEvent):
            events.append(event)
    return events


async def wait_for(predicate: Callable[[], bool], timeout: float) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            raise TimeoutError("condition not met within " + str(timeout) + " s")
        await asyncio.sleep(0.05)


def count_around(bars: tuple[object, ...], moment: datetime) -> int:
    start, end = data.ns(moment - timedelta(minutes=30)), data.ns(moment + timedelta(minutes=30))
    return sum(1 for bar in bars if start <= bar.ts < end)


def manual_price_check(bars: tuple[object, ...]) -> str:
    if not bars:
        return "no bars in the pre-roll window"
    first = bars[0]
    opened = datetime.fromtimestamp(first.ts / 1e9, tz=UTC).strftime("%Y-%m-%d %H:%M UTC")
    return (
        f"check by hand: {len(bars)} bars, first at {opened} closed at {first.close / 100:.2f}; "
        "compare with a NinjaTrader chart without merge"
    )


def equal_fields(bars: tuple[object, ...], expected: tuple[object, ...]) -> bool:
    return len(bars) == len(expected) and all(
        all(getattr(left, field) == getattr(right, field) for field in FIELDS)
        for left, right in zip(bars, expected, strict=False)
    )


def differences(bars: tuple[object, ...], expected: tuple[object, ...]) -> str:
    return "; ".join(
        f"ts={left.ts} "
        + " ".join(
            f"{field}:{getattr(left, field)}!={getattr(right, field)}"
            for field in FIELDS
            if getattr(left, field) != getattr(right, field)
        )
        for left, right in zip(bars, expected, strict=False)
    )


def compare(live: list[BarEvent], history: tuple[object, ...]) -> list[str]:
    history_by_ts = {bar.ts: bar for bar in history}
    diffs: list[str] = []
    for event in live:
        bar = event.bar
        other = history_by_ts.get(bar.ts)
        if other is None:
            diffs.append(f"ts={bar.ts} missing from history")
            continue
        for field in FIELDS:
            if getattr(bar, field) != getattr(other, field):
                diffs.append(
                    f"ts={bar.ts} {field} live={getattr(bar, field)} history={getattr(other, field)}"
                )
    return diffs


def fake_config(token: str, check_data: data.CheckData) -> FakeConfig:
    return FakeConfig(
        token=token,
        history=data.history_by_contract(check_data),
        status=data.feed_status(check_data),
        live_bars=tuple(Bar(PROTOCOL_VERSION, event.bar, event.close_delay_ms) for event in check_data.live),
    )
