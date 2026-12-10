VERDICT: pass
EVIDENCE: `bash C:\Users\user\AppData\Local\Temp\flow-nt-bridge-addon\compile.sh` (Roslyn csc -target:library -langversion:7.3, all `bridge/ninjatrader/addon/**/*.cs`, NinjaTrader.Core.dll, NinjaTrader.Gui.dll, Newtonsoft.Json.dll and .NET 4 WPF refs) -> COMPILE_OK; `%APPDATA%/Python/Python313/Scripts/uv.exe run python scripts/check_bridge.py --fake` -> 8 PASS lines ending `PASS live_equals_history: 3 live bars, 4 history bars`; `uv run python scripts/check_static.py` -> `static check ok`; `uv run pytest -q` -> `93 passed in 3.56s`; `uv run ruff check .` -> `All checks passed!`; `uv run ruff format --check .` -> `98 files already formatted`; `git grep -n -i user -- bridge scripts packages docs ':!docs/memory.md'` -> `no user-name paths`; `node .flow/lib/cli.mjs check` -> `check ok`
BLOCKING:
- none
MINOR:
- fixed: B1 `BridgeSession.cs` `CloseAfterError` enqueues the typed error, completes the writer and delays the hard close until the frame is drained; bad token and bad version now reach the client.
- fixed: B2 `BridgeGuard.cs` wraps all dispatcher actions, NinjaTrader callbacks, AddOn lifecycle and server start/stop/handle; escaping exceptions are logged, never rethrown into NinjaTrader.
- fixed: B3 `BridgeHistory.cs` builds the request inside the try and catches every fault with a typed error, and `Start()` recreates its cancellation token.
- fixed: B4 `BridgeClock.cs` no longer claims a bar closed without a tick; `BridgeMarketData.cs` hooks market data for history requests and `BridgeHistory.cs` drops the newest unconfirmed bar in a current range.
- fixed: B5 `BridgeLiveFeed.cs` tracks first-observed/eligible/stale/recovering state, suppresses unobserved minutes, and fills gaps from history as `source=history` bars; connection status now feeds that state.
- fixed: B6 `BridgeBar.cs` returns null for no-value prices; history and live paths discard those bars, while `invalid_bar` stays for off-grid or incoherent OHLC.
- fixed: B7 `BridgeMessages.cs` decodes UTF-8 strictly and catches numeric conversion failures; `BridgeServer.cs` converts handler faults into `error{request_failed}`.
- fixed: B8 `BridgeMarketData.cs` and `BridgeLiveFeed.cs` lock all shared maps/state and marshal callbacks through the dispatcher; `BridgeSession.cs` uses interlocked heartbeat reads and writes.
- fixed: B9 `NtBridgeAddOn.cs` now calls a synchronous `BridgeServer.Stop()` that closes listeners/sessions and joins tasks before Terminated returns.
- fixed: B10 `scripts/bridge_check/data.py` derives session days, session-open/break marks and the front quarterly expiry from `--day`/today; `check_bridge.py` takes overrides and `scripts/check_static.py` rejects calendar literals in code.
- fixed: B11 `runner.py` reports every item with PASS/FAIL/SKIP and guards each item against exceptions; `bridge_client` exposes the real history chunk count for the chunking check.
- fixed: B12 `bridge/ninjatrader/README.md` and the two research docs now use `%USERPROFILE%`; `git grep` for the owner's user name is empty in scope.
SUGGEST:
- Register `scripts/check_static.py` and the Python gates in `.flow/config.json` `checks`; the report cannot edit `.flow/` under this task's rules.
- Add the C# fixture round-trip test from M16 so the shared JSON fixtures are checked automatically on Windows.
