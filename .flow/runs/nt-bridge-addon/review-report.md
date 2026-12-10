# Review: NinjaTrader AddOn and check script

VERDICT: fail

EVIDENCE:
1. C# compiles against the installed NinjaTrader 8 DLLs (Roslyn from VS2019 BuildTools, .NET Framework 4.8 reference set, all `bridge/ninjatrader/addon/**/*.cs`):
```
csc.exe -nologo -target:library -langversion:7.3 -out:...\NtBridge-review.dll \
  -reference:C:\Windows\Microsoft.NET\Framework64\v4.0.30319\{mscorlib,System,System.Core,System.Xml,System.Xaml,System.Runtime.Serialization}.dll \
  -reference:C:\Windows\Microsoft.NET\Framework64\v4.0.30319\WPF\{WindowsBase,PresentationCore,PresentationFramework}.dll \
  -reference:"C:\Program Files\NinjaTrader 8\bin\{NinjaTrader.Core,NinjaTrader.Gui,Newtonsoft.Json}.dll"
EXIT=0        (no warnings, no errors)
```
2. `uv run pytest -q` -> `88 passed in 3.49s` (EXIT=0); `uv run ruff check .` -> `All checks passed!`; `uv run ruff format --check .` -> `95 files already formatted`.
3. `uv run python scripts/check_bridge.py --fake` -> 8 PASS, exit 0, e.g. `PASS chunked_history: 1340 bars, time order True, more than one chunk True`, `PASS live_equals_history: 3 live bars, 4 history bars`.
4. `node .flow/lib/cli.mjs check` -> `check ok` (EXIT=0).
So the code builds and the harness passes, but the requirements below are not met; verdict is fail.

BLOCKING:

B1. `bridge/ninjatrader/addon/Server/BridgeSession.cs:183`, `:204`, `:210` with `:99-119` (`Close`) and `:221-246` (`WriteLoop`) - the typed error can be lost. `Send(...)` only enqueues on a `BlockingCollection`; `Handle` then returns false and `ReadLoop`'s `finally Close()` runs, which calls `cancel.Cancel()` and `stream.Close()`/`client.Close()` before the writer drains the queue. A bad token or bad version therefore reaches the client as a TCP reset instead of `error{bad_token|bad_version}`. Fails AC1 and the task 004 "bad token -> typed error then close" check. Fix: write the final frame synchronously (or drain the queue) before closing, and do not cancel the writer until the queue is empty.

B2. Exceptions can escape into NinjaTrader. `addon/BridgeDispatcher.cs:9-18` runs actions inline or via `BeginInvoke` with no try/catch; `addon/MarketData/BridgeMarketData.cs:66-72, 77-89, 94-103, 108-121` post lambdas with no try/catch; `BridgeMarketData.cs:145-158` (`OnMarketData`, a NinjaTrader callback) and `addon/MarketData/BridgeLiveFeed.cs:106-130` (`OnBarsUpdate`, a BarsRequest callback) run without a guard. `addon/NtBridgeAddOn.cs:42-61` catches only `InvalidDataException`/`IOException`, so `SocketException`/`ArgumentException` from `Dns.GetHostAddresses` (`addon/Server/BridgeServer.cs:163`) or `UnauthorizedAccessException`/`JsonException`-adjacent failures from `BridgeConfig.Load` reach `OnWindowCreated`. This violates the hard requirement "no exception can escape into NinjaTrader". Fix: wrap every dispatcher action and NT callback, and make `Start`/`Stop` catch and log all failures.

B3. A history request can hang with no typed error. `addon/MarketData/BridgeHistory.cs:25` is fire-and-forget (`_ = Execute(...)`); `:47` `CreateRequest(...)` is outside the try; `:64-78` catches only `BridgeBarException`, `OperationCanceledException`, `InvalidOperationException`. Any other fault (BarsRequest constructor, `GetTime`, `NullReference`, `TimeoutException`, `ObjectDisposedException`) faults the task unobserved and the client never receives `error{request_failed|request_timeout}`. Fails AC10. Same pattern in `BridgeLiveFeed.cs:29-39` (`CreateRequest` before the try). Fix: move construction inside the try and add a catch that always replies with a typed error.

B4. A forming (partial) bar can be sent from a history request. `addon/MarketData/BridgeClock.cs:50-51` returns `true` from `IsClosed` when `!HasTick`; `BridgeHistory.cs:102` filters only by `[start,end)` plus `clock.IsClosed(openNs, 0)`, and history instruments never receive ticks (`BridgeMarketData.cs:66-72` creates a clock but only `HandleSubscribe` at `:86-87` hooks `Instrument.MarketDataUpdate`). With no tick the clock reports every minute closed, so the current partial bar is returned. Fails AC7 / spec "forming bar never sent", and the probe says the provider request can include it. Fix: subscribe temporarily for the requested instrument, or treat no-tick as not closed and clamp to the known data time.

B5. AC13 (minute not observed from the start must not go out live) and gap recovery are missing. `addon/MarketData/BridgeLiveFeed.cs:125-129` sends `LastBarNs` on any `ts > LastBarNs` and jumps forward; nothing resets state on connection loss or feed return (no connection-status hook in `BridgeLiveFeed`; `BridgeMarketData.Stop` only calls `live.Stop`). After a feed gap the last partially observed minute is sent as live and the missing minutes are silently skipped, with no history fetch and no gap report. Fails AC13/AC16. Fix: track feed status and the first observed minute; on loss/resume mark the state stale, suppress live output until a full minute is observed, and fill the gap from history.

B6. A price with no value is not discarded as the spec requires. `addon/MarketData/BridgeBar.cs:48-51` throws `BridgeBarException("no value")` for `-1.797e308`/NaN/Inf, and `BridgeHistory.cs:64-67` turns that into `error{invalid_bar}` for the whole request; `BridgeLiveFeed` does the same when broadcasting. Spec line 36 says such a price is discarded (probe: first tick can carry `-1.797e308`). Fix: skip bars/fields with no value; keep `invalid_bar` only for off-grid/incoherent OHLC.

B7. Malformed numbers in a frame escape the protocol layer. `addon/Protocol/BridgeMessages.cs:184-197` calls `token.Value<int>()`/`Value<long>()` without catching `OverflowException`, and `BridgeSession.cs:196` calls `host.Handle` with no try; `ReadLoop` catches only `BridgeProtocolException`/`IOException`/`ObjectDisposedException`. An out-of-range `request_id` or `ts` kills the connection with no typed error. Fails AC1/AC10. Fix: catch conversion errors in `Parse` and reply `error{request_failed}`.

B8. Shared state is read and written from different threads without synchronisation. `BridgeMarketData.cs` dictionaries (`keysByInstrument`, `contractsByInstrument`, `clocks`, `hookedInstruments`) are mutated on the dispatcher (`:84-87, 101-102, 184-186`) and read in `OnMarketData` (`:145-158`); `BridgeLiveFeed` state (`Series`, `LastBarNs`, `LastSentNs`, `states`) is mutated in `OnBarsUpdate` (`:106-130`) and read/written by the 250 ms timer (`:56-63`) and `OnMarketData` (`:65-80`). Only `BridgeClock` is locked. Risk: dictionary corruption, duplicate or missing bars (AC11). Fix: marshal every NT callback through `BridgeDispatcher` or lock all shared state.

B9. Termination does not release resources before returning. `addon/NtBridgeAddOn.cs:63-70` does `_ = current.Stop()` and returns; `BridgeServer.cs:63-92` is `async` and only then stops the listener, `marketData`, sessions and awaits the tasks. Task 004 done-when requires listener and handlers released on Terminated so a recompile works; a recompile can race the still-running shutdown and the port stays bound. Fix: make Terminated wait for shutdown completion (joined task) without blocking on socket I/O.

B10. Hardcoded 2027 dates and expiry in the check script (owner request: static data that breaks later). `scripts/bridge_check/data.py:9` `EXPIRY = "2027-03"`, `:13` `SUMMER_DAY = 2027-06-01`, `:14` `WINTER_DAY = 2027-01-15`, `:15` `ROLL_START = 2027-02-01`, `:19-24` session-open/last-break/outside-RTH constants, `:25-29` `LIVE_TIMES`; `scripts/check_bridge.py:19` defaults `--day` to `2027-06-01`. Today is 2026-12-10, so the default real run asks the 2027-03 contract for June 2027 data, after its expiry and in the future; it cannot pass. After March 2027 every check uses an expired contract. `runner.py:96-100, 104-116, 125-145, 232-236` also pin those days. Fix: derive the front quarterly expiry from `--day`/today (third Friday of Mar/Jun/Sep/Dec), default `--day` to the last completed session, compute session open and break marks from the chosen day in `ZoneInfo("America/New_York")`, and make the roll window an optional flag that reports SKIP when absent.

B11. The script does not prove the AC21 chunking item and does not report per-item PASS/FAIL. `scripts/bridge_check/runner.py:96-100` sets `enough = not self.fake or len(bars) > MIN_CHUNK_BARS`, so a real run prints `more than one chunk=True` without checking the chunk count or end marker; `:117-122` checks only symbol/expiry labels for raw prices (AC21 asks for unadjusted prices before a roll). `Checker.run` (`:62-77`) calls the checks sequentially with no per-check try, so the first typed error (e.g. expired contract from B10) aborts the whole run with a traceback instead of printing `FAIL <item>`. Fails task 006 and AC21.

B12. Absolute path exposing the owner's user name in a new file. `bridge/ninjatrader/README.md:8` `C:\Users\user\Documents\NinjaTrader 8\bin\Custom\AddOns\` and `:33` `C:\Users\user\Documents\NinjaTrader 8\bridge-addon.json`. Owner asked for this check explicitly. Fix: use `%USERPROFILE%` / `Globals.UserDataDir` wording (line 9 already does).

MINOR:

M1. `BridgeSession.cs:249-265` checks `elapsed > timeout` before sending, so with 5 s/15 s the close happens at ~20 s (four intervals), not three (AC5).
M2. `BridgeMarketData.cs:157` calls `SendStatus()` on every usable Last tick; `:106-122` posts a lambda that JSON-encodes and broadcasts `feed_status` on every one. Floods the 256-entry queue and does encoding work on the market thread (AC6 exposure). Send only on change, on subscribe and on welcome.
M3. `BridgeMarketData.cs:118` computes `connected` only from `contractsByInstrument`, so it reports `false` before any subscribe; `BridgeServer.cs:113` sends `feed_status` before `BridgeSession.cs:216` sends `welcome` (late joiner may see status before welcome). AC18 ordering.
M4. `BridgeServer.cs:179-183`: unauthenticated sessions have no hello timeout and stay in the `sessions` HashSet until the peer disconnects - unbounded sockets. Add a hello deadline and/or max sessions.
M5. `BridgeHistory.cs:14, 28-31`: `Stop` cancels a single CTS created at construction and never recreates it; any later request on the same instance is instantly cancelled.
M6. `BridgeLiveFeed.cs:97-100` replies `data_disconnected` but does not `Remove(state)`, leaving a stray live request; `:136-138` returns silently when `FindIndex` misses and never advances `LastSentNs` (retries forever, no typed error).
M7. `BridgeConfig.cs:45-51`: empty `host` is treated as non-loopback (token required) although README says empty means 127.0.0.1; `"LOCALHOST"` is not recognised (case-sensitive comparison).
M8. `.flow/code-standards.md` deviations: `BridgeLog.cs:37` `catch (Exception ...)` without a type; `BridgeHistory.cs:33-80` `Execute` is ~46 lines (>40).
M9. `NtBridgeAddOn.cs:48` reads the config file synchronously on the NT UI thread; `BridgeSession.cs:78-82` can close a socket from the UI thread when the queue overflows. Small, but outside "no NT thread blocked by socket or file I/O".
M10. `BridgeSession.cs:60-63` `RemoteAddress` touches `client.Client` and can throw `ObjectDisposedException` after close; it is used in error logging.
M11. Frame interop asymmetry: Python decoder accepts length 0, C# `BridgeFrames.cs:40-41` rejects `<= 0`.
M12. `scripts/check_bridge.py:38` sets client `history_timeout=15.0` while the server default is 30 s (`BridgeConfig.cs:37`); `runner.py` `live_matches_history` waits only `--live-seconds` (default 10) for one real bar and then fetches history that may not include it yet - flaky against the live bridge.
M13. Static instrument list and trading-hours template names: `BridgeContract.cs:46` allowlists `MNQ`/`MES`/`MGC` and `:51` maps `MGC` to `"CME Commodities ETH"`, all in code. Adding an instrument needs a rebuild; at minimum the allowlist and template names should be config-driven.
M14. Pre-existing user-name leaks in docs (not this change, owner asked): `docs/research/dataframe-trading-lessons.md:3`, `docs/research/nt8-barsrequest-update.md:20`, `docs/memory.md:13`, plus generated `.flow/current-run.json:3`.
M15. Invalid UTF-8 is not rejected: `BridgeMessages.cs:154-168` catches `DecoderFallbackException` but `Encoding.UTF8.GetString` uses replacement fallback, so bad bytes silently become U+FFFD.
M16. AC20 fixture sharing is not automated: the C# side never reads `packages/contracts` fixtures; field names/types match only by inspection. No C# test project exists.

Not verified (no web, no NinjaTrader run): the thread on which `Instrument.MarketDataUpdate` and `BarsRequest.Update` fire, `Connection.Connections` nullability, `DelayedDataArgs` semantics, real provider bar contents, and the NinjaScript F5 compile. Nothing was copied into NinjaTrader and NinjaTrader was not started.

SUGGEST:

S1. Harness (owner request): add a project check `scripts/check_static.py` and register it in `.flow/config.json` `checks` (currently empty). It should fail the flow when a tracked file contains an absolute home path (`C:\Users\<name>`, `/home/<name>`, `C:\Documents and Settings`) or a calendar literal with a year that will expire (`20\d\d-\d\d` outside tests/fixtures), and the reviewer step should list fixed dates, static allowlists and absolute paths as a mandatory check. This defect (B10, B12, M13, M14) would have been caught before the review.
S2. Add the Python gates to the flow checks so the implementer sees them before dispatch: `uv run ruff check .`, `uv run ruff format --check .`, `uv run pytest`, `uv run python scripts/check_bridge.py --fake`.
S3. Add a small C# fixture round-trip test (read `packages/contracts/fixtures/*.json`, parse with `BridgeMessages.Parse`, rebuild and compare) built by a script in `scripts/`, so AC20 is proven automatically instead of by inspection.
S4. Generate the fake-bridge fixtures from the chosen `--day` instead of fixed 2027 constants (`data.py:53-69`), so date rot is caught by the fake run.
