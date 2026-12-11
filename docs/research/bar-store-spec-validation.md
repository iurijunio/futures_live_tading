# bar-store spec validation

Question: does `docs/features/004-bar-store/spec.md` hold against the constitution, PRD, memory, the research files and the current `domain`/`contracts` code, before implementation starts? Date: 2026-12-10. Owner-intentional decisions (no events table, history-only storage, 5% limit on final days with force, one file per symbol and trading-day year, no provider comparison) are not listed.

Counts: 1 contradictions 12 | 2 dropped research items 11 | 3 acceptance criteria 9 | 4 forced rework 6 | 5 ambiguities 12.
Blocking: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.11, 2.2, 5.1, 5.2.

## 1. Contradictions (ranked)

1.1 "No instrument in code" / AC15. Problem: `domain/instruments.py` has an `INSTRUMENTS` dict literal naming MNQ, MES, MGC, and `contracts/bars.py` `validate_bar` checks symbols against it. AC14 (new symbol needs no code change) and AC15 (grep finds symbols only in registry data) fail on today's code, and the spec never says to migrate it. Fix: state that the registry data replaces `INSTRUMENTS`, that `validate_bar` gets the registry passed in, and that the migration is part of the feature.

1.2 Storage "Write rules" (commit record makes files visible together) vs AC6/AC7. Problem: DuckDB readers open the hive files by path; per-file renames are visible one at a time, so a multi-file batch can be seen half-applied. A commit record only helps the writer. Fix: readers read through a manifest or generation pointer that the commit switches; state it in Storage (research dq #2). Without it AC7 cannot hold.

1.3 Status per day, `missing` vs per minute. Problem: per day, `missing` means "expected session, no stored bar, not final". A complete, connected fetch that returned no bars gives minutes `no_bar_reported` (not holes), but the day is `missing`. The spec also says `missing` is the only hole. Fix: day `missing` only when at least one minute is `missing`; define the zero-bar complete day explicitly.

1.4 Status per minute vs `in_progress`. Problem: minutes after `as_of` on an open session match no rule, so they fall to `missing`, which contradicts "in_progress is not evaluated for holes". Fix: add a per-minute rule for `ts > as_of` (for example `in_progress`), before `missing`.

1.5 `market_wide_gap` vs "Out of scope: choosing the contract to follow". Problem: the status needs "the most traded contract of every symbol", which is contract selection. Memory line 21 says "every contract of a group"; the spec says "most traded contract of every symbol". Fix: define how bar-store picks it (or take it as input), and record the change from memory.

1.6 Trading day: constitution line 32 and memory line 11 ("CME session 18:00-17:00 ET defines the trading day") vs a metals group that may trade 24/7. Problem: the spec never defines `trade_date` or a day for a 24/7 group, and `trading_day()` in `sessions.py` is hardcoded. Fix: amend the constitution/memory for groups with a schedule as data, or define `trade_date` for 24/7 groups; state that `trading_day` stays pure with the schedule as parameter.

1.7 "Tests name calendar groups, not symbols" vs AC18 (names MNQ and MES). Fix: reword AC18 to "two symbols of the equity index group".

1.8 Storage estimate. Problem: "3 to 5 MB per contract-year" but the file is per symbol-year and holds every listed contract (quarterly, about 4 a year). 10 symbols x 15 years x 4 contracts x 4 MB is about 2.4 GB, not under 1 GB. Fix: restate per symbol-year with contracts per year, or recompute.

1.9 "History fetched after the day closes is complete" (Why live bars). Problem: contradicts the spec's own `final_with_gaps`, and the NT8 probe shows fetches can be partial. Fix: "is the only source treated as final".

1.10 "complete fetches" (market_wide_gap) vs "complete, connected fetch" (missing, no_bar_reported). Fix: one defined term.

1.11 Constitution and AGENTS.md rules absent from the spec. Problem: no mention of the `contracts` module for the new batch, reply, last-ts and status messages (with `schema_version` and subject names); int64 price columns and zstd in Parquet; JSON stdout logs; no OS-specific code outside `bridge/` (the single-instance lock and rename behaviour must be portable). Fix: add a "Contracts and platform" section and one AC for each.

1.12 "LondonStrategyEdge ... 0.28% of 2.6 million minutes" (Why). Problem: the review gives 0.27% for all 2,619,655 overlap minutes; 0.28% is the non-roll subset (2,413,122). Fix: quote one matching pair.

## 2. Research items assigned to bar-store and dropped without a note

2.1 NT8 time zone name stored per fetch, fetch rejected if it changes (dq #16). Fix: add the field and the check.
2.2 `retrieved_at` per fetch (dq #1). The "fetch after close" rule for `final` needs a time, and the spec does not say the store checks it against the day close. Fix: add `fetched_at` to the fetch record and state whether it is checked.
2.3 Session-shape check per trade date: first bar opens 18:00 ET, last opens 16:59 ET; convert NT8 close time to open once (dq #5, section 4.1; lessons "convert in one place"). The spec has only per-bar checks, so an off-by-one at the open shows as `missing`, not a rejection.
2.4 Reject a fetch whose requested expiry differs from the one the bridge reports; each bar's `expiry` must equal the batch contract (dq 4.8).
2.5 NT8 sentinel `-1.7976931348623157E+308` (dq 4.10). The "non-finite price" check cannot fire on int64 wire values; state where the bridge drops the sentinel.
2.6 "Keep unfillable gaps recorded" (deferred-scenarios). The spec says "known gaps keep their history" but defines no table or fields (dq transitions: end time).
2.7 Holiday row fields `verified_on` and halt/reopen times (cme-holiday table, dq #10). The spec has only a checked flag and a URL.
2.8 Report-only items: corrections churn (3+ changes, dq 4.14), post-commit coverage recheck (4.3), daily volume and bar count vs previous fetch (4.15). Fix: keep or mark as dropped.
2.9 `calendar_mismatch` report instead of rejecting a whole batch (dq #14). Owner choice, not recorded. Fix: record the choice.
2.10 cme-holiday-calendar recommendation 4 keeps the Globex overnight schedule in code. The spec moves it to data (consistent with dq 6.1 and memory line 22). Fix: say the spec overrides that recommendation.
2.11 Outlier "first bar of a segment" for event breaks (dq #6). No events exist, so breaks from missing runs are undefined (see 5.7).

## 3. Acceptance criteria

3.1 AC7 and AC6 (reader never sees a mix; "in DuckDB too"). Cannot pass as designed; depends on 1.2. Fix: specify the reader contract, and make AC7 a Windows-only test with a named hook.
3.2 AC9 "the force command". No name, interface or request field. Fix: define the field, and add a check that a forced batch is logged as forced.
3.3 AC11 "several consecutive minutes", "a multiple of the recent median", K values. A test cannot assert flags without numbers. Fix: put N, K and the window in the registry and cite the values in the AC.
3.4 AC15 is a grep, not a test. Fix: a pytest that scans `packages/domain`, `services/bar_store`, `packages/contracts` for symbol strings outside the registry data.
3.5 AC19 covers a changed bar only. "A bar that fills a known gap" moves a day back to `complete` but has no AC. Fix: add one.
3.6 AC17 "covers every status". No fixtures or report schema defined (see 5.9). Fix: name the fixture per status and the report fields.
3.7 Behaviour with no AC: fetch record fields and the final-time check (2.2); session-shape (2.3); expiry instants and first/last minute per contract (AC14 tests only a symbol); multi-account independence (PRD; add a check that keys and messages carry no account); lost or timed-out reply, resend idempotent; corrections log time (AC3); load log content (first and last bar per session, duration); `in_progress` and future minutes (1.4); the outlier exemption after a missing run; registry or table errors at load time; JSON stdout logs (1.11).
3.8 AC8 (single instance) does not say how the lock is taken or released after a crash, nor the Linux behaviour. Fix: name the mechanism and add a stale-lock case.
3.9 AC6 needs a crash injection point (before commit record). Fix: name the hook in the spec.

## 4. Later features forced to hardcode an instrument or rework this design

4.1 `INSTRUMENTS` in code (1.1): `live-bars` and `strategy-runner` would extend the same dict.
4.2 Reader contract (1.2): `strategy-runner` and `history-backfill` read during writes; if left open, the reader design changes later.
4.3 `since` = last stored `ts`, history only, so it lags up to one day. `live-bars` cannot resume from it. Fix: say the value is the history cursor, and that live resume is a `live-bars` concern.
4.4 `expiry rule` as pure named functions without inputs, but "third last business day" needs CME holidays. Fix: the rule takes the calendar as an argument.
4.5 Registry: does it list each contract, or generate contracts from the rule? `history-backfill` needs the list. Fix: state it.
4.6 `market_wide_gap` makes one contract's status depend on other symbols' fetches. A per-contract report API will need group context later. Fix: state the report scope (per group or per contract) now.

## 5. Ambiguities an implementer would have to guess

5.1 Calendar, "outside the years the holiday table covers": a missing holiday row in a covered year becomes a false `missing` minute. Fix: a per-year declaration of full coverage, separate from the per-row `verified` flag (cme-holiday section 3). Blocks.
5.2 Calendar and registry, expiry instants: the equity last-trade time is unverified (08:30 CT per TradeStation, 09:30 ET per a CFTC filing); the metals rule was not found (dq 7). Fix: mark both `unverified` in the registry; AC cannot pass until fixed. Blocks.
5.3 Storage, formats: registry and holiday table format (TOML, CSV, or Parquet, which only `bar_store` may write); the small tables (DuckDB or Parquet); commit record and manifest location; file name in each hive folder; column types.
5.4 Write rules, request and reply: subject names, message structs, typed error names (live bar, missing fetch record, check failure), and the `provider connection name` value.
5.5 Checks: "most traded contract" measured how, over which window, and roll handling (1.5).
5.6 Checks: "several consecutive minutes" for `stale`, and the "recent median" window for `outlier` and `volume_spike`.
5.7 Checks: what a "session segment" is when a run of missing minutes splits the session (outlier comparison).
5.8 Write rules, 5%: denominator (bars of the day or expected minutes), per day or per batch, whether gap-fills count as changes, and whether a "final" fetch must be complete and connected.
5.9 Status and queries: per contract or per group, range format, response fields (AC16, AC17).
5.10 `trading_day()`: new signature and where the schedule is passed (1.6).
5.11 Storage: `trade_date` and `expiry` column types; `flags` type (list, bitmask, or string); volume type.
5.12 Storage: how a session across 31 December gets its file when a batch spans two years (AC10 covers one bar only).
5.13 Load log, corrections log and known gaps: retention and whether they are queried or only written (see 2.6).

## Process note
New contracts, tables and dependencies (spec sections Storage, Write rules, Contracts) require the `architecture-reviewer` agent before the feature is done (CLAUDE.md), if it exists in `.claude/agents`. Not checked here.
