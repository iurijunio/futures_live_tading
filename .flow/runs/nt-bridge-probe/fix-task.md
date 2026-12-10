# Fix: nt-bridge platform probe

Fix the two blocking items from the review, in `bridge/ninjatrader/probe/`. Full report with the
minor items: `C:/Users/mrRobot/Documents/Neturna/futures_live_tading/.flow/runs/nt-bridge-probe/review-report.md`.
Fix a minor item only if it affects whether the four questions can be answered.

1. `BridgeProbe.cs` live updates: subscribe `liveRequest.Update` (`EventHandler<BarsUpdateEventArgs>`)
   before calling `Request()`, remove it before `Dispose()`, and read the bars from
   `args.BarsSeries` / `liveRequest.Bars` (the sender is the `BarsRequest`). Do not use
   `Bars.BarsUpdate`. Background: `docs/research/nt8-barsrequest-update.md` in the main checkout;
   the installed `Documents/NinjaTrader 8/bin/Custom/SuperDomColumns/@Volume.cs:330-343` shows the use.
2. `ProbeLog.Write` must never throw into NinjaTrader nor block its threads: queue lines to a single
   background writer that catches I/O errors and reports them in NinjaTrader's output, and flush it
   on Terminated. Do not write one line per tick; throttle the tick log.

Done when: it compiles against the installed NinjaTrader DLLs (show command and output), and the
README matches the log fields.
