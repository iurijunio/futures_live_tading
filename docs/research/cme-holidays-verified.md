# CME holidays verified against cmegroup.com (partial, 2026-12-10)

Status: PARTIAL. Only one holiday per group was read from a CME page. Every other draft row stays unverified. No file under `config/` or `packages/` was changed.

## What the CME page is
- https://www.cmegroup.com/tools-information/holiday-calendar.html redirects to https://www.cmegroup.com/trading-hours (the "CME Group Holiday and Trading Hours" page). It is a JavaScript widget, not a list of PDFs.
- The widget only serves the 2026 and 2027 calendar years ("with the 2026 and 2027 calendar year the CME Group will be providing downloadable holiday calendars"). The 2026-2027 holiday list in its date picker starts at Labor Day 2026-09-07. Nothing for 2019-2025 was found on the page. The per-holiday "Holiday Schedule" links point to the same page (`#trading-holiday-hours`), not to PDFs.
- The URL hash `#tradeDate=YYYY-MM-DD` is overwritten by the widget with the next holiday, so dates cannot be set by URL. Dates are chosen by clicking the date picker.
- `get_page_text` returned the first-rendered state only (Christmas 2026) even after the widget changed date; screenshots are the reliable read. Times on the page are CT; ET = CT + 1h.
- "Download data" needs a CME account (login); not used.

## Verified rows

### equity_index (CME Equities), source https://www.cmegroup.com/trading-hours#tradeDate=2026-12-25
| date | holiday | kind | halt time ET | source URL | verified |
|---|---|---|---|---|---|
| 2026-12-24 | Christmas Eve | early_close | 13:15 (12:15 CT) | https://www.cmegroup.com/trading-hours#tradeDate=2026-12-25 | yes |
| 2026-12-25 | Christmas | holiday_closed (no session shown for trade date Fri 25 Dec; reopens Sun 27 Dec per CME ClearPort/BTEC notes) | n/a | https://www.cmegroup.com/trading-hours#tradeDate=2026-12-25 | yes |

### metals (CME Metals), same source
| date | holiday | kind | halt time ET | source URL | verified |
|---|---|---|---|---|---|
| 2026-12-24 | Christmas Eve | early_close | 13:45 (12:45 CT) | https://www.cmegroup.com/trading-hours#tradeDate=2026-12-25 | yes |
| 2026-12-25 | Christmas | holiday_closed (no session shown for trade date Fri 25 Dec) | n/a | https://www.cmegroup.com/trading-hours#tradeDate=2026-12-25 | yes |

Note: the widget groups "Equities" and "Metals" as product groups; individual MNQ/MES/MGC rows were not opened.

## Other facts read from the same page (context only)
- 2027 Globex holiday list: Good Friday 2027-03-26, Christmas 24-26 Dec 2027 (BrokerTec and ClearPort tables show Fri 2027-12-24 as the Christmas observance), New Year's Eve 2027-12-31 "Markets Open".
- 2027-12-31 is shown as open (FX Spot+ and ClearPort: "New Year's Eve - Open"/unaffected); the draft has no row for it.
- The 2027 Juneteenth entry is Fri 2027-06-18 and Independence Day entry is Mon 2027-07-05, matching the draft dates.
- 2026 Globex holiday dates match the draft dates (MLK 01-19, Presidents 02-16, Good Friday 04-03, Memorial 05-25, Juneteenth 06-19, Independence 07-03, Labor 09-07, Thanksgiving 11-26, Christmas 12-25, New Year 2027-01-01). These come from date ranges only, not per-group halt data, so kinds are not verified.

## Differences from draft TOML rows
- Kind changed: none confirmed. Christmas Eve 2026 early_close and Christmas 2026 holiday_closed agree with the equity draft rows.
- Metals Christmas 2026-12-25 is early_close in the draft; CME shows no session for that trade date, so the draft is wrong (should be holiday_closed). This is the one confirmed kind change (1).
- Date missing: no complete comparison possible. Candidates seen: none beyond 2027-12-31 being open (no draft row needed).
- Date extra: none confirmed.

## Years fully verified
- equity_index: none.
- metals: none.

## Not read
- 2019-2025 for both groups: no CME source reachable (widget only serves 2026-2027).
- All 2026 and 2027 rows except Christmas Eve and Christmas 2026: widget needs per-date clicks; not done.
- web.archive.org copies were not tried.
