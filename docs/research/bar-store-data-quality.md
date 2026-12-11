# bar-store: data-quality review of the agreed decisions

Date: 2026-12-10. Scope: spec draft `docs/features/004-bar-store/spec.md`, the decisions in the
coordinator brief, and the current code in `domain` and `contracts`. Items marked **[unverified]**
could not be checked against a primary source in this run. CME pages on cmegroup.com timed out on
fetch, so CME facts below come from search snippets, CME PDFs seen only as snippets, or third-party
guides.

## 1. Findings, ranked by impact

1. **Critical. A missing minute has no reliable meaning.** The spec says "missing" means no stored
   bar, and that the store cannot tell a minute with no trades from a bar never downloaded. That
   leaves four different causes under one label: exchange halt, exchange outage, provider gap, and
   quiet market. The fix is to record what was fetched. Store one `fetch_coverage` row per fetch
   (caller, contract, requested range, provider, `retrieved_at`, NT8 time zone, connection state
   before and after, reply complete yes/no). A minute inside a complete, connected fetch with no bar
   becomes `no_bar_reported`. It is not "no trades" in the strict sense, because a halt also looks
   like this. Halts come only from the events table (section 3). The NT8 probe showed a request made
   while disconnected returns `NoError` with partial data, so the connection check is required.

2. **Critical. The batch is not all-or-nothing across files.** A batch that spans two years or two
   contracts writes several Parquet files. A crash between two renames leaves half the batch
   applied. AC7 tests only one file. Fix: write every temp file, fsync, then write a commit record
   (a batch journal). Startup finishes or rolls back any journal without a commit record. The
   alternative is a manifest with a generation number: readers read the manifest and then the
   files it names, so a rename never changes what a reader sees. **[unverified]** On Windows,
   `os.replace` over a Parquet file that a DuckDB reader still has open may raise a sharing error.
   Test this on the owner's machine. If it fails, readers must open a generation, not a path.

3. **Critical. The rule for corrections after `final` is undefined.** The spec says a changed bar
   replaces the stored one. It does not say what happens to a `final` day when a later fetch changes
   a bar, or fills a known gap. Define it (section 2, transitions). Also add a guard against a bad
   provider fetch replacing good data: if more than N% of one day's bars would change in one batch
   (N to be set by the owner, e.g. 5%), reject the batch and report it. A bad replacement of a
   correct day is the largest risk here, because the old values are kept only in the corrections
   log.

4. **High. Expected minutes are hardcoded to CME equity hours.** `domain/sessions.py` hardcodes
   17:00 and 18:00 ET, the Saturday closure, and the weekday sets. The decisions say a product group
   has its own calendar, and CME's 24/7 notices cover crypto and metals (section 4, sources). A
   24/7 group has no closed day except the maintenance break. So the weekly schedule (open weekday
   and time, close weekday and time, daily break) must be data per calendar group, not code. The
   "instrument name in code" rule is met today only because `sessions.py` has no instrument name.
   **[unverified]** whether MGC (not the 1-ounce gold contract, which CME moved to 24/7 in mid-2026)
   already trades 24/7. Check before writing the MGC group.

5. **High. `ts` convention vs the bridge.** The spec and constitution say `ts` is the bar open time
   in UTC. The NT8 probe showed NT8 bar times are close times in the NT zone (the last bar of a
   session was 18:00 BRT, i.e. 17:00 ET). The bridge must subtract one minute and convert once, in
   one place. Add a store check of session shape per trade date: the first bar opens at 18:00 ET
   (Sunday or the previous session day), and the last bar opens at 16:59 ET. An off-by-one minute
   or a one-hour DST error fails this check, which the per-bar checks do not catch.

6. **High. The outlier rule crosses session boundaries.** "Gap from the previous close" would flag
   every Sunday 18:00 ET open, every holiday reopen, and every halt resume. The comparison must use
   the previous bar of the same continuous trading segment, with segments broken by the calendar and
   by events. Also decide whether the reference is the last close or the last settlement. Settlement
   is not in the bars (see check 4.6).

7. **High. A contract's life is not in the data model.** `expiry` is `YYYY-MM` (`contracts/bars.py`).
   That cannot say whether a day is before listing, after the last trade, or partly in life. Add
   `first_trade_utc` and `last_trade_utc` per contract to the registry. Compute them from the product
   rule, not from NT8 metadata: the NT8 probe showed `Instrument.Expiry` was early September for a
   contract whose real expiry was later. **[unverified]** The equity expiry time: the TradeStation
   snippet gives 08:30 CT on the third Friday, and a CFTC filing gives 09:30 ET. The metals rule
   (third last business day) was not found. Both need the CME contract-spec page.

8. **High. The Hive year is ambiguous.** `symbol=<S>/year=<YYYY>/` does not say whether the year is
   the UTC year of `ts` or the trade-date year. Example: 2026-12-31 22:30 UTC is trade date
   2027-01-01 in the 18:00 ET session. Decide: partition by trade-date year, and store `trade_date`
   as a column. Otherwise a single day's gap report reads two files.

9. **Medium. `final` mixes two situations.** The spec's `final` covers a day with no holes and a day
   with known gaps. Those need different statuses (section 2). Also, a day with zero bars after the
   second fetch is a provider finding and needs its own status.

10. **Medium. The holiday table is only as good as its verification dates.** CME says trading hours
    are usually finalized about two weeks before a holiday. Rows drafted from third-party sites will
    be wrong at least sometimes. Examples: Juneteenth 2026 (Friday 19 June) has no equity halt time
    (only the CME settlement snippet "no settlement prices on Jun 19 2026"); Good Friday 2027
    (26 March) is closed for the trade date, but the equity halt time was not found. Each row needs
    `verified_on`, `source_url`, and a status `verified` or `unverified`. An `unverified` row gives
    status `unverified_calendar`, not a normal day and not a holiday.

11. **Medium. Halts and outages have no public feed the store can use.** See section 3. The 2025-11-27/28
    Globex outage (cooling failure at CyrusOne's Aurora site) stopped trading for about 10 hours
    according to press coverage. The store must learn of it from a manually entered, source-linked
    event, not from the bars.

12. **Medium. Zero volume is not enough.** A bar with volume 0 cannot have a price range: no trades
    means open, high, low and close are the same value (or are carried forward). Add the check
    `volume == 0 implies O == H == L == C`. A violation is a rejected bar, or a flag `suspect` if the
    owner prefers. Without it, a provider filler bar with a real price range passes as a quiet
    minute.

13. **Medium. Repeated volume.** The NT8 probe saw 30,457 volume where history later gave 13,515,
    because the history request ran while the subscription was open. The rule "history is refetched
    after close; the second fetch replaces" fixes it, but only if the first fetch is not marked
    `final`. Add flags `volume_spike` (volume above K times the rolling median of the same minute of
    day, same contract) and `stale` (same OHLC and volume for N consecutive minutes with volume > 0).
    Both are flags, not rejects.

14. **Medium. Bars on calendar-closed or post-halt minutes.** The spec rejects bars outside the
    session. For an early close, a bar after 13:00 ET on a Monday holiday means the table is wrong or
    the provider is wrong. The reject should name the calendar row, so the owner can fix the table.
    A batch rejected because of one bad table row blocks the whole day. Consider a `calendar_mismatch`
    report that names the row, plus the reject. Owner choice.

15. **Low. Settlement is not `last`.** Bars carry last trade prices. Settlement is a separate daily
    value with its own times: equity index settlement is 4:00 pm ET (CME settlement FAQ). Gold settlement
    on the early day of 23 December 2027 was 12:30 ET (CME 2027 settlement PDF, snippet). Do not
    store settlement in the bar table, and do not compare the last bar with settlement.

16. **Low. The NT8 time zone must be pinned and checked.** The probe showed NT8 configured to
    `E. South America Standard Time` (UTC-3). Brazil stopped DST in 2019 **[unverified, from general
    knowledge]**. Store the NT8 zone name in every `fetch_coverage` row, and reject a fetch whose zone
    changed.

17. **Low. Spec wording.** The Gaps section lists four statuses, not the five in the brief (no
    `unknown_calendar`, no `not_listed` or `expired`). AC14 is listed after AC13 and before AC12. The
    spec does not say `final` can be reversed. Fix these when the spec is redone.

## 2. Status model

Two levels, each with mutually exclusive statuses. The store assigns exactly one status per minute
per contract, and exactly one per trade day per contract. Evaluate in the priority order listed. An
`as_of` UTC time must be passed in, because `in_progress` depends on the clock. `domain` must not read
the clock.

### 2a. Per expected minute (per contract)

Priority order, first match wins:

| # | Status | Definition |
|---|---|---|
| 1 | `bar` | A stored history bar exists for (symbol, expiry, ts). Its flags are separate and may mark it `during_event` (anomaly). |
| 2 | `not_listed` | The minute is before the contract's `first_trade_utc`. |
| 3 | `expired` | The minute is after the contract's `last_trade_utc`. |
| 4 | `unknown_calendar` | The trade date is outside the years the calendar table covers. |
| 5 | `unverified_calendar` | The trade date falls on a calendar row marked not verified. |
| 6 | `outside_session` | The calendar does not expect trading. `reason` is one of `weekend`, `daily_break`, `holiday_closed`, `after_early_close`, `before_late_open`. |
| 7 | `exchange_outage` | The minute is inside a confirmed outage event for the group. |
| 8 | `halted` | The minute is inside a confirmed halt event for the group or symbol (price limit, dynamic circuit breaker, exchange-declared halt). |
| 9 | `no_bar_reported` | Expected minute, no bar, inside a complete connected fetch, and no event. Not proof of no trades. |
| 10 | `missing` | Expected minute, no bar, not inside any complete connected fetch (never fetched, short reply, or fetched while disconnected). This is a hole. |

Only `missing` is a hole. `no_bar_reported` and the event statuses are not holes.

### 2b. Per trade date per contract

Priority order, first match wins:

| # | Status | Definition |
|---|---|---|
| 1 | `not_listed` | No minute of the trade date is inside the contract's life, and the date is before it. |
| 2 | `expired` | No minute of the trade date is inside the contract's life, and the date is after it. |
| 3 | `unknown_calendar` | The trade date is outside the calendar's covered years. No missing ranges are claimed. |
| 4 | `unverified_calendar` | The trade date's calendar row is not verified. No missing ranges are claimed. |
| 5 | `closed` | The calendar expects zero minutes for the trade date (holiday with no session). |
| 6 | `in_progress` | The session has not closed as of `as_of`. Not evaluated for holes. |
| 7 | `missing` | Expected minutes > 0, zero stored bars, not final. |
| 8 | `partial` | Expected minutes > 0, at least one stored bar, at least one hole (`missing`), not final. |
| 9 | `complete` | Expected minutes > 0, no hole, not final. |
| 10 | `final` | The second fetch after close is recorded, and there are no holes. |
| 11 | `final_with_gaps` | The second fetch is recorded, there are holes, and at least one stored bar. The holes are known gaps. |
| 12 | `final_no_data` | The second fetch is recorded, and there are no stored bars for any expected minute. |

Transitions:
- A new bar on a `complete` or `partial` day recalculates the status, and does not change `final`
  (not applicable).
- A changed bar, or a bar filling a known gap, on a `final`, `final_with_gaps` or `final_no_data`
  day moves the day to `complete` or `partial` (recalculated). Its `final` status must be earned
  again by a new second fetch. The corrections log records the reason. Known-gap records stay, with
  an end time.
- `final` is set only by the caller that fetched after close (history-backfill). The store does not
  infer it.

`closed` vs `missing`: a holiday with no session is `closed`, not `missing`. A day with an expected
session and no bars is `missing`. This is the difference the brief asked for.

Open question for the owner: should a day with a `halted` event and no other holes be `complete`?
This draft says yes. Its holes are none, and the event explains the quiet minutes.

## 3. Calendar and event sources, and what each can give

| Event | Deterministic from a table | Detectable from bars | Public record | How to store |
|---|---|---|---|---|
| Weekend | Yes (code) | - | - | Computed in `domain` |
| Daily maintenance break | Yes (code, per group) | - | CME notices (SER 8921 gives equity 4-5 pm CT) | Per group schedule (data) |
| Weekly open and close | Yes (per group schedule, data) | - | CME notices | Per group schedule (data) |
| DST shift | Yes (zone rules, code) | Session shape check | - | Use zoneinfo, convert once |
| Exchange holiday, closed | Yes if the row is verified | Bars on a closed day | CME holiday calendar, CME clearing advisories | Holiday table, `verified_on`, `source_url` |
| Early close, late open | Yes if the row is verified | Bars after close; missing tail | CME holiday calendar and settlement-time PDFs | Holiday table |
| Contract first and last trade | Yes (rule plus registry) | Bars before first or after last | CME contract specs and rulebook | Registry: `first_trade_utc`, `last_trade_utc` |
| Equity price limit halt (7/13/20%) | No | A run of missing minutes after a large move | CME price-limit FAQ and rulebook; per-event notices not confirmed | Events table, `confirmed` |
| Metals dynamic circuit breaker (2-minute halt) | No | A short run of missing minutes after a fast move | CME DCB FAQ; per-event notices not confirmed | Events table, `confirmed` |
| Sub-minute velocity pauses | No | Not visible at 1-minute resolution | - | Not modelled **[unverified]** |
| Exchange-wide outage (e.g. 27-28 Nov 2025) | No | Long run of missing minutes on all groups at once | CME notices (not found in this run); press coverage | Events table, `confirmed` with source URL |
| Provider or NT8 gap | No | Missing minutes in a fetch | Bridge connection log | `fetch_coverage`, not an event |

Recording:
- Halts and outages are not deterministic and not in the bar stream. The store cannot read them.
  The owner adds them by hand to a checked-in `events` table, each with `start_utc`, `end_utc` (no
  open end), `scope`, `kind`, `source_url`, `verified_on`, `confirmed`. Unconfirmed events do not
  change any status. They appear in the gap report as a hint on a `missing` range.
- A detection script in `scripts/` may propose events from long runs of missing minutes. Each one is
  checked against CME notices before it is merged.
- Provider and NT8 gaps are never events. They are the absence of a complete `fetch_coverage` row.

Public record found in this run:
- CME Globex notices are published at `cmegroup.com/notices/electronic-trading/YYYY/MM/YYYYMMDD.html`.
  The search index shows notices for 2026-03-30, 2026-07-13, 2026-08-17, 2026-09-28 and 2026-10-05.
  Their content was not read (fetch timed out), so do not treat their subjects as verified.
- Press coverage of the 27-28 Nov 2025 outage: Globex was down for about 10 hours, starting about
  20:40 CT on Thursday and restored about 14:46 CT on Friday (ThinkAdvisor, Bloomberg). No CME notice
  text was found.
- A February 2026 metals and natural gas halt was reported, but the date could not be confirmed.
- Whether CME publishes a per-event notice for each DCB halt on Globex: **[unverified]**.

## 4. Other data-quality checks the spec lacks

Ranked by impact. "Reject" means the batch fails (all-or-nothing). "Flag" means stored with a flag.

1. **Session shape per trade date** (reject the batch on failure): first bar at 18:00 ET (for a
   session), last bar open 16:59 ET, all bars in one calendar segment. Catches the 1-minute offset
   and the DST and double-conversion bugs of the dataframe_trading incident.
2. **Zero volume implies O = H = L = C** (reject, or flag `suspect`).
3. **Trade-date coverage recheck after write** (report only): after a commit, recompute the day's
   status from the files. Catches a file that does not match its batch.
4. **Settlement is not `last`**: never compare bar close with settlement for validation. Settlement
   belongs in a separate daily table if it is ever stored.
5. **Volume spike** (flag `volume_spike`): volume above K times the rolling median of the same
   minute of day and contract. Start with K = 10; the owner sets it.
6. **Stale or repeated bars** (flag `stale`): identical OHLC and volume over N consecutive minutes
   with volume > 0. N = 5 as a start.
7. **Outlier with segment boundaries** (flag `outlier`): range or gap versus the previous bar of the
   same segment, scaled by the median of recent bars. Exempt the first bar of a segment.
8. **Wrong contract** (reject): a bar with `ts` after the contract's `last_trade_utc`, or before
   `first_trade_utc`. Also reject a fetch whose requested expiry differs from the expiry the bridge
   reports. **[unverified]** whether NT8 exposes the contract name per bar.
9. **Price sanity across contracts of one symbol** (report only): on a roll, the spread between the
   two contracts should stay inside a normal band. Useful later for `history-backfill`, not for the
   store.
10. **Tick grid and non-finite values** (reject): already in the spec for the grid. Also reject NaN,
    infinity, and the NT8 sentinel `-1.7976931348623157E+308`. The bridge should drop the sentinel
    before it reaches the store.
11. **Replacement budget** (reject the batch): see finding 3.
12. **Bars during an event** (flag `during_event`): a bar inside a confirmed halt or outage. The
    status stays `bar`, and the flag shows the anomaly.
13. **Fetch metadata check** (reject): the NT8 zone name, connection state before and after, and
    reply completeness must be present in the batch. A batch without them cannot write coverage.
14. **Corrections churn** (report): a bar that changes three or more times is listed, so the owner can
    see a provider that flips values.
15. **Daily volume and bar count** (report only): per day, total volume and the count of bars,
    compared with the previous fetch. A large change is a sign of a repeated-volume or missing-tail
    problem.

## 5. Daylight saving time

### 5a. US rule and the trade date

US DST: starts second Sunday of March, 02:00 local; ends first Sunday of November, 02:00 local
(Energy Policy Act of 2005, in force from 2007). **[unverified in this run, from general knowledge]**

- 2026: DST starts Sunday 8 March; ends Sunday 1 November.
- 2027: DST starts Sunday 14 March; ends Sunday 7 November.

CME hours are in ET and CT. The two zones change on the same day, so CME's CT and ET wall times both
move together. The 17:00 to 18:00 ET daily break is 21:00 to 22:00 UTC in summer and 22:00 to 23:00
UTC in winter.

A trade date runs from the previous day's 18:00 ET to this day's 17:00 ET. In absolute time that is
23 hours in every case. No session contains the 02:00 transition, so each regular trade date has
1380 expected minutes.

### 5b. Concrete UTC examples

| Local event (ET) | Offset | UTC | Note |
|---|---|---|---|
| Fri 2026-03-06 17:00 | EST | 2026-03-06 22:00 | Last close before spring DST |
| Sun 2026-03-08 18:00 | EDT | 2026-03-08 22:00 | Open of trade date Mon 9 Mar. Weekend is 48 h in absolute time |
| Mon 2026-03-09 17:00-18:00 | EDT | 21:00-22:00 | Daily break |
| Sun 2026-03-01 18:00 | EST | 2026-03-01 23:00 | Ordinary Sunday open before the change |
| Fri 2026-10-30 17:00 | EDT | 2026-10-30 21:00 | Last close before fall DST |
| Sun 2026-11-01 18:00 | EST | 2026-11-01 23:00 | Open of trade date Mon 2 Nov. Weekend is 50 h |
| Mon 2026-11-02 17:00-18:00 | EST | 22:00-23:00 | Daily break |
| Fri 2027-03-12 17:00 | EST | 2027-03-12 22:00 | Last close before spring DST |
| Sun 2027-03-14 18:00 | EDT | 2027-03-14 22:00 | Open of trade date Mon 15 Mar. Weekend 48 h |
| Mon 2027-03-15 17:00-18:00 | EDT | 21:00-22:00 | Daily break |
| Fri 2027-11-05 17:00 | EDT | 2027-11-05 21:00 | Last close before fall DST |
| Sun 2027-11-07 18:00 | EST | 2027-11-07 23:00 | Open of trade date Mon 8 Nov. Weekend 50 h |

Examples of holidays, with the time from third-party guides (not verified against CME):
- Labor Day, Mon 2026-09-07: equity halt 12:00 CT = 13:00 EDT = 17:00 UTC (guides disagree on 13:00
  vs 14:00 ET). Metals halt 1:30 CT = 14:30 EDT = 18:30 UTC.
- Good Friday, Fri 2026-04-03: trade date closed. The Thursday 18:00 ET session (2026-04-02 22:00 UTC)
  belongs to the Friday trade date, so it is not expected. The calendar must cover this case.

### 5c. Transition weekends and the code

- Spring: Friday ends at 22:00 UTC; Sunday opens at 22:00 UTC. In absolute time the weekend is 48 hours,
  one hour shorter than usual. A gap check with a fixed 49-hour weekend threshold would misfire.
- Fall: Friday ends at 21:00 UTC; Sunday opens at 23:00 UTC. The weekend is 50 hours.
- In code: convert to UTC once and compare. Do not add `timedelta` to an aware datetime in a
  `zoneinfo` zone across a transition. Python does that arithmetic on wall-clock time, so the absolute
  result is off by an hour. `sessions.py` does `astimezone` correctly; a future function that adds
  `timedelta(days=5)` to a ET datetime does not.

### 5d. Other countries' DST

CME hours are set in US zones, so UK, EU, and Japanese rules do not change CME hours. Japan has no
DST. But UK and EU DST start and end on different dates from US DST **[unverified, from general
knowledge]**. In 2026 the UK changes on 29 March and 25 October, US on 8 March and 1 November. London
and New York are one hour apart in other weeks. Anything the owner reads or compares in London time
shifts for about three weeks each spring and autumn. The store uses UTC, so this does not affect the
data, only the owner's reading.

NT8's configured zone (UTC-3) has no DST **[unverified, from general knowledge]**. A fixed-offset zone is
safe, but it must be checked (finding 16).

## 6. Hardcoding risks for later features

1. `domain/sessions.py` hardcodes the CME equity schedule. Move the weekly schedule and daily break
   to per-group data before `bar_store` reads it. A 24/7 group (crypto, and possibly metals) would
   otherwise be wrong.
2. `domain/instruments.py` has tick, point value, and symbol only. Add `calendar_group`, `expiry_rule`
   (a named rule, e.g. `third_friday`, `third_last_business_day`), and the outlier and volume-spike
   parameters. Keep the rule implementations few and named in code; the parameters and the mapping
   from symbol to rule are data. Adding a product with an existing rule then touches data only.
3. Domain has no I/O, so the holiday and event tables cannot be read inside `domain`. The service
   reads the checked-in file and passes parsed objects in. Test the parser separately.
4. `contracts/bars.py` `EXPIRY_PATTERN` (`YYYY-MM`) cannot express last trade. Keep the contract key
   as symbol and expiry in the registry, not in the bus message.
5. `contracts/bars.py` imports `INSTRUMENTS` for validation. A new product must be in the registry
   before it can be validated; the registry must be data-driven.
6. The `flags` and `fetch_coverage` columns are store-only. Do not add them to the bus message unless
   a caller needs them; that would bump `SCHEMA_VERSION`.
7. Tests in AC11 name MNQ, MES and MGC. Use calendar groups in the tests and pass the symbol only to
   the registry lookup, so a new product needs no test change.

## 7. Sources

CME (search snippets; pages not fetched unless noted):
- SER 8921, equity index maintenance 4-5 pm CT and Sunday 5 pm CT open (2022): https://www.cmegroup.com/notices/ser/2022/02/SER-8921.pdf
- Equity index later close and daily limits advisory Chadv12-423: https://www.cmegroup.com/tools-information/lookups/advisories/clearing/Chadv12-423.html
- SER-6554, equity halt 3:15-3:30 pm CT removed: https://www.cmegroup.com/tools-information/lookups/advisories/market-regulation/SER-6554.html
- Daily settlement time change FAQ: https://cmegroup.com/education/articles-and-reports/faq-daily-settlement-price-determination-time-change.html
- US equity index price limits FAQ: https://www.cmegroup.com/trading/equity-index/faq-us-based-equity-index-price-limits.html
- Dynamic circuit breakers FAQ: https://www.cmegroup.com/solutions/market-access/globex/trade-on-globex/faq-dynamic-circuit-breakers.html
- Understanding price limits and circuit breakers: https://www.cmegroup.com/education/articles-and-reports/understanding-price-limits-and-circuit-breakers
- Trade crypto, energy and metals 24/7: https://www.cmegroup.com/markets/trade-crypto-energy-and-metals-24-7.html
- 1-ounce gold and 10-barrel crude expansion to 24/7 (PDF, snippet): https://www.cmegroup.com/globex/files/1-ounce-gold-and-10-barrel-crude-futures-expansion-to-24-7-trading.pdf
- CME holiday calendar (fetch timed out): https://www.cmegroup.com/tools-information/holiday-calendar.html
- 2027 Christmas settlement times (PDF, snippet): https://www.cmegroup.com/tools-information/holiday-calendar/files/2027/christmas-holiday-settlement-times-2027.pdf
- Juneteenth 2026 settlement times (PDF, snippet): https://www.cmegroup.com/tools-information/holiday-calendar/files/2026/juneteenth-day-settlement-times-2026.pdf
- Electronic trading notice 2026-03-30 (listed, not read): https://www.cmegroup.com/notices/electronic-trading/2026/03/20260330.html

Third-party (secondary; use for cross-checks only):
- Crosstrade 2026 hours: https://crosstrade.io/blog/cme-trading-hours-2026
- Crosstrade 2027 hours and holidays: https://crosstrade.io/blog/cme-trading-hours-2027
- PipBack holiday schedule: https://pipback.com/tools/cme-holiday-schedule
- TradeStation Micro E-mini specs, expiry 08:30 CT third Friday (snippet): https://www.tradestation.com/learn/market-basics/futures/micro-e-mini-futures/micro-e-mini-futures-contract-specifications/
- Ironbeam Micro Gold specs, daily halt 4-5 pm CT (snippet): https://www.ironbeam.com/knowledge-base/micro-gold-futures-mgc-contract-specifications/

Outage (press):
- ThinkAdvisor, 2025-11-28: https://www.thinkadvisor.com/amp/2025/11/28/cme-restarts-most-operations-after-hours-long-outage/
- Insurance Journal, 2025-12-01: https://www.insurancejournal.com/news/midwest/2025/12/01/849319.htm
- Bloomberg, 2025-11-28: https://www.bloomberg.com/news/articles/2025-11-28/cme-partially-restores-operations-with-restart-of-forex-platform

Repo:
- `docs/features/004-bar-store/spec.md`, `docs/research/cme-holiday-calendar.md`, `docs/research/deferred-scenarios.md`, `docs/research/nt8-probe-results.md`, `docs/research/dataframe-trading-lessons.md`, `docs/constitution.md`, `packages/domain/src/domain/sessions.py`, `packages/domain/src/domain/instruments.py`, `packages/contracts/src/contracts/bars.py`.

Not verified in this run (listed so the owner can check): equity price-limit halt times and the 2:25 pm
CT window; metals DCB threshold (the 10% figure is from a 2020 notice snippet); MGC and GC status
after 2026 24/7 changes; GC and MGC last-trade rule; Juneteenth 2026 and Good Friday 2027 halt times;
whether CME publishes per-event halt notices; NT8 per-bar contract name; the Windows rename-while-open
behaviour; US, UK, and Brazil DST facts (general knowledge).
