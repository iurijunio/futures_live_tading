# NinjaTrader 8 integration for an external backend (Python/Rust)

Question: how can an external service pull MNQ/MGC/MES history, receive live data, and place/cancel/modify orders and read positions via NinjaTrader 8 (2026)? Used to choose the integration approach.

## Answer
- Orders and positions: no official NT8 public order API. Options are the ATI file route (OIF, one-way) or the ATI DLL, or a NinjaScript add-on/strategy that opens a TCP/WebSocket socket to the backend (two-way). The socket route is the only one that gives live data plus two-way control.
- Official REST/WebSocket API exists but is Tradovate-based (NinjaTrader Brokerage/Tradovate accounts only), not NT8 itself. It is cloud-hosted and OS-independent.
- Live CME data is a paid non-pro subscription, not a license feature. Free license = sim plus delayed data.
- NT8 is Windows-only. Linux can only reach it over the network.

## Evidence
- ATI routes (file, DLL NtDirect.dll, email) and OIF commands (PLACE, CHANGE, CANCEL, CLOSEPOSITION, FLATTENEVERYTHING, etc.), folder `Documents\NinjaTrader 8\incoming`, files `oif*.txt`, unique names required - https://static.ninjatrader.com/support/helpGuides/nt8/order_instruction_files_oif.htm (help page, undated; no deprecation notice found)
- ATI help index lists file, DLL and email routes - https://static.ninjatrader.com/support/helpGuides/nt8/what_can_i_do_and_how_.htm (undated). Third-party 2026 commentary says ATI carries no market data - unverified.
- OIF is write-only from the outside; position/order readback needs the DLL or NinjaScript - inferred from the command list, unverified against DLL docs.
- Open-source NT8 bridges: `mattalford/ninja-socket` (WebSocket indicator + Python example, activity unverified) - https://github.com/mattalford/ninja-socket. No maintained NT8 ZeroMQ bridge found. darwinex DWX ZeroMQ connector is MT4 and archived (Feb 2022) - https://github.com/darwinex/dwx-zeromq-connector (reference design only). PyNinjaTrader is commercial (MQL5 marketplace), websocket-based, not reviewed.
- Forum-level precedent for TCP listener plus NinjaScript order execution exists; ZeroMQ DLL load in NT8 failed in a 2016 thread - https://elitetrader.com/et/threads/using-zeromq-from-within-ninjatrader-assistance-bitte.299842 (old, unverified for NT8).
- Tradovate-based NT/Tradovate API: REST + WebSocket, token pair (accessToken for REST/trading WS, mdAccessToken for market-data WS), market-data WS `wss://md.tradovateapi.com/v1/websocket` (demo host `md-demo`) - https://docs.ninjatrader.com/market-data/authentication (undated; no rate limits or history info stated).
- API key eligibility per support article (cited by secondary sources, page not fetchable): live funded Tradovate account, minimum $1,000 balance, paid API Access add-on, prop/eval accounts excluded; real-time or historical data over WebSocket requires CME sub-vendor agreement - https://support.ninjatrader.com/s/article/Tradovate-API-Access (via search summary; unverified in full).
- Pricing (page dated 2026-12-07 in its own text): Sim+ $35/mo (keeps CME L1 bundle after trial); multi-broker add-on $99/mo; third-party integrations $0.05-$0.25/contract (+ possible $10/mo); CME L1 bundle $12/mo ($4 per exchange); CME L2 bundle $48/mo ($16 per exchange); non-pro vs professional ($156/mo per exchange CME) - https://ninjatrader.com/futures/blogs/how-much-does-ninjatrader-cost/
- Funded NinjaTrader Brokerage accounts get CME and Eurex L1 free - same URL.
- New accounts get 14-day live sim trial; afterwards delayed data unless a feed is bought or account funded. No delay figure (the 15-min number) appears on the pricing page - unverified; treat "15 min" as the user's reported figure.
- Free license: sim trading unlimited; live orders need a live license key (Lifetime/Monthly). Free Direct keys from some brokers lack ATM strategies, OCO, Strategy Wizard, Market Replay - https://forum.ninjatrader.com/forum/ninjatrader-7/platform-technical-support/7386-free-live-trading-version (NT7-era forum, staff replies; old). Third-party 2026 review: Free tier $0, Monthly $99, Lifetime $1,499 (price reported differently by other sources, $1,099 in one) - unverified.
- Activity fee: $35 per 30 days for accounts with no live trade (legacy $25) - same pricing URL.
- Broker list for free/paid license: no current official page found; Rithmic/CQG not verified.
- Historical export: no official limit doc found. Forum reports: UI export in ~3-month blocks, single-expiry export only covers the contract's active period, tick data kept server-side ~1 year, IB requests time out after heavy pulls (5 min) - https://forum.ninjatrader.com/forum/ninjatrader-8/platform-technical-support-aa/1182214-trouble-loading-large-amounts-of-data-in-nt8 and .../1314737-export-historical-data-for-the-last-10-years (old threads, unverified for 2026). Scripted export via NinjaScript loop is the usual workaround.

## Linux constraint
NT8 runs only on Windows. A Linux backend works only if NT8 stays on a Windows host (VM/box) and the bridge is network-based (TCP/WebSocket). The Tradovate-based API does not need NT8 at all and is the only Linux-native path, but it requires a Tradovate account and CME agreement.

## Recommendation
1. Build a NinjaScript AddOn/Strategy on Windows exposing a length-prefixed JSON protocol over TCP (or WebSocket) to the backend. It gives live bars/ticks, order place/change/cancel, positions and account state. Backend (Python or Rust) connects over the LAN, so it runs on Windows now and Linux later.
2. Use the ATI OIF route only as a fallback (one-way, no live data).
3. For history, prefer NT8 scripted export into files the backend reads, or a dedicated historical provider; verify limits on a real account first (unverified).
4. Data: buy CME Level 1 (about $4-$12/mo) for real-time; the free license is sufficient for sim and development.
5. Evaluate the Tradovate API as a second adapter if you need Linux-native operation without NT8, after confirming the funded-account and CME agreement terms.

Sources checked: links above. Dates: most pages undated; pricing page 2026-12-07; forum threads older (2016-2024).
