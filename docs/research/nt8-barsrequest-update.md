# NT8 BarsRequest real-time updates

Question: For NinjaTrader 8.1.x NinjaScript AddOns, which event delivers real-time bar updates from a BarsRequest: `BarsRequest.Update` or `Bars.BarsUpdate`? Must `Update` be subscribed before `Request()`? How to stop it?
Use: the nt-bridge AddOn needs a live bar feed from a BarsRequest.

## Answer
- Use `BarsRequest.Update` (`EventHandler<BarsUpdateEventArgs>`). Verified: official docs define it as the handler for subscribing/unsubscribing to bar update events.
- `Bars.BarsUpdate` is NOT documented. The local `NinjaTrader.Core.xml` `NinjaTrader.Data.Bars` section (lines 49-192) lists no event at all, and the official BarsRequest page names no such member. Treat it as nonexistent/unverified; do not use it.
- Subscribe before `Request()`. Verified by the official sample and by `@Volume.cs` (line 341 `Update += OnBarsUpdate`, line 343 `Request(...)`). Whether a late subscription misses bars is NOT verified.
- Stop: `BarsRequest.Update -= handler;` then `BarsRequest.Dispose();` then set the reference to null. Verified by the official sample's Cleanup and by `@Volume.cs` lines 330-331 (unsubscribe old request before replacing it).
- The `Request` callback fires once for the historical load (`@Volume.cs` 343-359); live bars arrive through `Update`. Forum guidance (unverified in full): bars inside the Request callback are historical, bars inside `Update` are real-time.
- Official note: call a BarsRequest only once and subscribe to `Update`.
- Official note: in Playback, a BarsRequest yields bars up to the current playback time.
- Forum caution: `Request` is asynchronous; disposing while it runs is risky (forum summary, unverified).

## Evidence
- BarsRequest help page (official, undated) - https://ninjatrader.com/support/helpGuides/nt8/barsrequest.htm (redirects to https://static.ninjatrader.com/support/helpGuides/nt8/barsrequest.htm)
- BarsRequest docs (official, undated) - https://docs.ninjatrader.com/ninjascript/barsrequest.md
- Request() help page (official, undated) - https://ninjatrader.com/support/helpguides/nt8/request.htm
- Local: `C:\Users\mrRobot\Documents\NinjaTrader 8\bin\Custom\SuperDomColumns\@Volume.cs` lines 328-359 (Update subscribe/unsubscribe, Request callback)
- Local: `C:\Program Files\NinjaTrader 8\bin\NinjaTrader.Core.xml` lines 206-296 (BarsRequest members: `Update` event at 292, `Request` at 286; `Bars` class has no BarsUpdate event)
- Forum threads (community, dates not retrieved; discourse pages 404 or unreachable): https://forum.ninjatrader.com/forum/ninjatrader-8/add-on-development/1117913-barsrequest-update-barsseries-getask-getbid?p=1117929 and https://forum.ninjatrader.com/forum/ninjatrader-8/add-on-development/101905-barrequest-update?p=801506

## Not verified
- Exact 8.1.x behavior of `Bars.BarsUpdate` (no evidence it exists).
- Whether bars arriving before `Update` is subscribed are lost.
- Event args fields beyond what the official sample shows (MinIndex/MaxIndex used in sample loop).
- Forum details (post dates, staff replies) could not be retrieved.
