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
