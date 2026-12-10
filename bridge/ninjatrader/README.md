# NinjaTrader bridge AddOn

Read-only market-data server. It has no order, position or account code.

## Install

Copy every `.cs` file below **flat** into
`%USERPROFILE%\Documents\NinjaTrader 8\bin\Custom\AddOns\`
(the exact user-data folder is `NinjaTrader.Core.Globals.UserDataDir + "\bin\Custom\AddOns"`).
Do not copy folders or any other file into NinjaTrader.

| Source file | Destination file name |
| --- | --- |
| `addon/NtBridgeAddOn.cs` | `NtBridgeAddOn.cs` |
| `addon/BridgeLog.cs` | `BridgeLog.cs` |
| `addon/BridgeDispatcher.cs` | `BridgeDispatcher.cs` |
| `addon/BridgeGuard.cs` | `BridgeGuard.cs` |
| `addon/Protocol/BridgeMessages.cs` | `BridgeMessages.cs` |
| `addon/Protocol/BridgeFrames.cs` | `BridgeFrames.cs` |
| `addon/Protocol/BridgeConfig.cs` | `BridgeConfig.cs` |
| `addon/Server/BridgeSession.cs` | `BridgeSession.cs` |
| `addon/Server/BridgeServer.cs` | `BridgeServer.cs` |
| `addon/MarketData/BridgeTime.cs` | `BridgeTime.cs` |
| `addon/MarketData/BridgeClock.cs` | `BridgeClock.cs` |
| `addon/MarketData/BridgeBar.cs` | `BridgeBar.cs` |
| `addon/MarketData/BridgeContract.cs` | `BridgeContract.cs` |
| `addon/MarketData/BridgeFeedGuard.cs` | `BridgeFeedGuard.cs` |
| `addon/MarketData/BridgeLiveFeed.cs` | `BridgeLiveFeed.cs` |
| `addon/MarketData/BridgeHistory.cs` | `BridgeHistory.cs` |
| `addon/MarketData/BridgeMarketData.cs` | `BridgeMarketData.cs` |

## Configure

Create `%USERPROFILE%\Documents\NinjaTrader 8\bridge-addon.json` (outside this repository):

```json
{
  "enabled": true,
  "host": "127.0.0.1",
  "port": 9090,
  "token": "paste-a-long-random-token-here",
  "trading_hours": { "SYMBOL": "ETH trading-hours template name" }
}
```

`trading_hours` is optional; without an entry the AddOn uses the instrument's own template.
The AddOn also writes its messages to `bridge-addon.log` in the NinjaTrader user folder. Timing fields are `hello_timeout_ms` (10000),
`heartbeat_interval_ms` (5000), `heartbeat_timeout_ms` (15000),
`history_timeout_ms` (30000) and `bar_close_tolerance_ms` (1000). Set the same token in the
backend's `NT_BRIDGE_TOKEN` environment variable. With no `host`, the bridge listens on
`127.0.0.1` only. A non-loopback `host` with an empty `token` refuses to start. Do not commit the
real token.

## Compile

NinjaScript does not reference the JSON library by default. Once, in the NinjaScript Editor,
right-click the code, choose **References...**, **Add**, and select `Newtonsoft.Json.dll` from
`C:/Program Files/NinjaTrader 8/bin`. Without it the build fails with `CS0246` on `JObject`.

Then press F5. There must be no errors. The same files compile with:

```sh
csc -target:library -langversion:7.3 -out:NtBridge.dll \
  -reference:<framework>/mscorlib.dll -reference:<framework>/System.dll \
  -reference:<framework>/System.Core.dll -reference:<framework>/System.Xml.dll \
  -reference:<framework>/System.Xaml.dll -reference:<framework>/System.Runtime.Serialization.dll \
  -reference:<framework>/WPF/WindowsBase.dll -reference:<framework>/WPF/PresentationCore.dll \
  -reference:<framework>/WPF/PresentationFramework.dll \
  -reference:"C:/Program Files/NinjaTrader 8/bin/NinjaTrader.Core.dll" \
  -reference:"C:/Program Files/NinjaTrader 8/bin/NinjaTrader.Gui.dll" \
  -reference:"C:/Program Files/NinjaTrader 8/bin/Newtonsoft.Json.dll" \
  addon/**/*.cs
```

`<framework>` is `C:/Windows/Microsoft.NET/Framework64/v4.0.30319`. NinjaTrader already loads
Newtonsoft.Json 13.0.0.0 from its `bin` folder; no package is added to the repository.

## Manual checks

The AddOn starts when Control Center opens and stops on termination or recompile. In the
NinjaScript Output window check that:

1. `NtBridge: config: ...` names the file above and `NtBridge: listening on 127.0.0.1:9090`
   appears with no `NtBridge error` line.
2. Setting `"host": "0.0.0.0"` with an empty token prints a config error and opens no listener;
   restore the file afterwards.
3. Compile again with F5 while a client is connected: the old socket closes and a new
   connection is accepted.
4. With the real feed connected, run `python scripts/check_bridge.py` with `NT_BRIDGE_HOST`,
   `NT_BRIDGE_PORT` and `NT_BRIDGE_TOKEN` set. The session day, symbol and front expiry are derived
   from the current date; override them with `--day`, `--symbol` and `--expiry`. Pass `--roll-start`
   for the pre-roll raw-price check, otherwise that item reports SKIP. Do not use Playback or the
   Simulated Data Feed; the AddOn refuses them by provider type.
5. Run `python scripts/check_bridge.py --manual-reconnect`, stop and restart the AddOn when
   asked, and confirm the item passes.
6. Run `python scripts/check_bridge.py --manual-daily-break --day YYYY-MM-DD` near the 17:00 ET
   break, follow the instruction and confirm the last-bar item passes. Compare any `DIFF` lines it
   prints.

`python scripts/check_bridge.py --fake` needs no NinjaTrader and reports all items from the shared
`bridge_client` fake bridge.
