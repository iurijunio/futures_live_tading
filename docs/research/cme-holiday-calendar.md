# CME holiday and early-close calendar for bar-store (MNQ/MES/MGC)

Question: which library or table gives Globex holiday/early-close hours for equity index and COMEX metals, back to ~2010 and forward? Used to decide how the bar store expects minutes per trading day.

## Answer
Recommendation: a checked-in, hand-verified data table in the repo, generated once by a dev-only script. No runtime dependency. Neither library covers COMEX metals hours, and the CME-Equity hours are disputed.

## Libraries (checked 2026-12-10)
| | exchange_calendars | pandas_market_calendars |
|---|---|---|
| Latest release | 4.13.4, 2026-11-29 (PyPI) | 5.7.1, 2026-12-07 (PyPI) |
| License | Apache-2.0 | MIT |
| Python | >=3.10 | >=3.10 |
| pandas | unverified; examples return DatetimeIndex | min pandas 2.3 (v5.6.0) |
| CME code | `CMES` (no `XCME`) | `CME_Equity` (rsheftel), `CME_Bond`, `CME_Agriculture`, `CMEGlobex_Grains`, Globex crypto |
| COMEX metals calendar | not found | not found |

- exchange_calendars: PyPI https://pypi.org/project/exchange-calendars/ ; README https://github.com/gerrymanoim/exchange_calendars (no "XCME" match; lists CMES).
- pandas_market_calendars: calendar table https://pandas-market-calendars.readthedocs.io/en/latest/calendars.html ; PyPI https://pypi.org/project/pandas-market-calendars/ ; repo https://github.com/rsheftel/pandas_market_calendars
- pmc changelog: 5.3.2 (2026-04-04) fixes CME calendars (PR #456); CME_TradeDate added; CME_Equity hours reported as not matching CME's published schedule (GitHub issue, undated) - https://pandas-market-calendars.readthedocs.io/en/latest/change_log.html
- Accuracy: neither README makes a per-product accuracy claim. Overnight Globex session modelling: unverified for both.

## Holiday hours by product (ET; CT converted)
Third-party sources disagree; CME's own pages are JS-heavy and were not readable here.

| Holiday | Equity index (MNQ/MES) | Metals (MGC) | Source |
|---|---|---|---|
| Mon holidays (e.g. Memorial, Labor) | halt ~12:00 CT = 13:00 ET (crosstrade) or 1:00 PM ET (third-party 2026 guide) | halt 1:30 CT = 14:30 ET (third-party) | https://crosstrade.io/blog/cme-trading-hours-2026 ; https://pipback.com/tools/cme-holiday-schedule |
| Good Friday (2026-04-03) | no trading for that trade date; reopens Sun 18:00 ET | "other" CME/COMEX products copy Apr 2 settlements; GC not named | crosstrade (above) |
| Juneteenth (Fri 2026-06-19) | early halt, no time given | CME: no settlement prices for CME/CBOT/NYMEX/COMEX on Jun 19 2026 | https://www.cmegroup.com/tools-information/holiday-calendar/files/2026/juneteenth-day-settlement-times-2026.pdf (search snippet only; fetch timed out) |
| Thanksgiving (Thu) | closed day session | not stated | crosstrade |
| Day after Thanksgiving | early close ~12:00 CT (= 13:00 ET) | not stated | crosstrade |
| Christmas Eve / Christmas | Christmas closed; Christmas Eve closed in CME 2027 table (search snippet) | not stated | https://cmegroup.com/tools-information/holiday-calendar.html |
| July 3 (observed) | early halt, no time | not stated | crosstrade |

Disagreements: Good Friday full closure vs. settlement-only (pipback vs crosstrade); Monday halt 13:00 vs 13:00/14:00 ET depending on source. Do not average; verify per date against CME notices.

## Table-based alternative
- Sources: CME holiday page https://www.cmegroup.com/tools-information/holiday-calendar.html (2026 and 2027 downloadable calendars per CME); per-holiday PDFs (clearing advisories, settlement-time notices) under `/tools-information/holiday-calendar/files/<year>/`.
- Size estimate (unverified): ~8-12 US holiday dates per year, 2 product groups, 2-3 times each = roughly 20-30 rows/year, ~500 rows for 2010-2026.
- Each row: date, product group, halt/close (ET), reopen (ET), source URL, verified_on.

## Recommendation
1. Do not add a runtime dependency to `domain` (pure, no I/O, no clock). Use a checked-in table (e.g. `packages/domain/.../cme_calendar_data.*`) read by pure code.
2. Use `exchange_calendars` or `pandas_market_calendars` only in a dev script under `scripts/` to draft the table. Treat its output as a draft: CME_Equity hours are disputed and no metals calendar exists.
3. Verify each non-default row against a CME PDF before merging. Mark unverified years explicitly so the gap detector reports "unknown session" instead of false gaps.
4. Model Globex overnight (Sunday-Friday 18:00 ET start, 17:00-18:00 ET break) in the pure domain code, not in the table; only holiday exceptions go in the table.

## Contract hours and expiry (verified 2026-12-10)
Caveat: every cmegroup.com fetch and the web.archive.org fetch timed out or failed during this check. Facts below come from search-result excerpts of CME pages (page not fetched), marked "search excerpt". Re-check against the live pages before the spec relies on them.

1. MGC trading hours (COMEX, Globex)
- 24/7 move did not name MGC. The 2026 expansion covers 1-Ounce Gold (1OZ), effective Fri 2026-07-24: SER 9766 (2026-06-17) https://www.cmegroup.com/content/dam/cmegroup/notices/ser/2026/06/ser-9766.pdf ; Globex notice 2026-07-13 https://www.cmegroup.com/notices/electronic-trading/2026/07/20260713.html ; clearing notice 26-220 https://www.cmegroup.com/notices/clearing/2026/06/26-220.html (search excerpts). The 100-oz silver expansion (2026-09-11) also names no MGC. Status: no source found showing MGC changed - unverified (search excerpt only, not confirmed against MGC spec page).
- Standard MGC schedule: Sun-Fri 18:00-17:00 ET (17:00-16:00 CT), 60-minute daily break starting 17:00 ET (16:00 CT). Source: CME fact sheet and options spec SER 9247 https://cmegroup.com/notices/ser/2023/09/SER-9247.pdf (search excerpts) - verified (search excerpt, page not fetched). Note the options spec phrases the window as Sunday 17:00 CT open with a 16:00-17:00 CT maintenance period, which is the same instant.
- Trade-date definition for MGC: unverified. A CME notice summary says weekend trades from Friday evening through Sunday evening take the next business day's trade date; not tied to MGC.

2. MGC last trading day
- Listed months: Feb, Apr, Jun, Aug, Oct, Dec, nearest 24 months - verified (search excerpt) https://www.cmegroup.com/markets/metals/precious/e-micro-gold.contractSpecs.html
- Termination rule: "Trading terminates on the third last business day of the contract month" (delivery month) - verified (search excerpt) same URL; rulebook chapter 120 https://www.cmegroup.com/rulebook/NYMEX/1a/120.pdf not reachable.
- Examples: MGCZ26 last trade 2026-12-29; MGCG27 last trade 2027-02-24 - verified (search excerpt, CME calendar) https://www.cmegroup.com/markets/metals/precious/e-micro-gold/calendar
- Close time (ET or CT): unverified. Conflict: NinjaTrader describes trading ending on the third last business day of the prior month https://ninjatrader.com/futures/futures-contracts/metals/gold/ - CME text governs; treat NinjaTrader as wrong for MGC.

3. MNQ and MES last trading day and time
- Last trading day: third Friday of the contract delivery month - verified (search excerpt) for MNQ (CME contract spec https://www.cmegroup.com/markets/equities/nasdaq/micro-e-mini-nasdaq-100.contractSpecs.html) and MES (TradeStation https://www.tradestation.com/learn/market-basics/futures/micro-e-mini-futures/micro-e-mini-futures-contract-specifications/ ; CME MES spec not read).
- Time: 09:30 ET = 08:30 CT, the same instant. CME MNQ spec excerpt: 9:30 a.m. ET (search excerpt). Older Micro E-mini fact card https://www.cmegroup.com/trading/equity-index/files/cme-micro-e-mini-futures-fact-card.pdf and TradeStation: 8:30 a.m. CT (search excerpt). Physical MNQ options spec: 8:30 a.m. CT (search excerpt). The 9:15 a.m. figure is not supported by any source found - rejected.
- MES time: the 8:30 a.m. CT figure comes from TradeStation only; the CME MES spec was not read - unverified for MES; assume the same as MNQ until checked.
- Contract months: MNQ March, June, September, December - verified (search excerpts: CME and NinjaTrader). MES: March quarterly cycle - verified (search excerpt, CME source not read).
