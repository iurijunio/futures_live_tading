# Review: bar-store plan against spec, constitution and current code

Question: is `docs/features/004-bar-store/plan.md` ready to build from?
Answer: ok with changes. Blocked on B1, B2, B3, B4, B5, B12 (below). 2026-12-10.

Format per finding: plan section, problem, fix, blocks?

## Blocking

B1. Files / Run order. `validate_bar(bar, registry)` ripples beyond `contracts/bars.py`:
`contracts/bridge/messages.py` (`validate_message_bars`, `encode_message`, `decode_message`),
`contracts/bridge/frames.py` (`encode_frame`, `decode_frame`, `FrameDecoder`), and in
`bridge_client` `client.py`, `history.py`, `live.py`, `recovery.py`, `fake.py`, `config.py`, plus
`contracts/tests/test_bars.py` and bridge tests. The plan names none of them and no run owns them.
Also `contracts/subjects.py` is missing from Files. Fix: add an explicit task in run 1 that threads
the registry through these, with tests, or keep protocol decode structural and move registry checks
to the consumer. Blocks: yes.

B2. Run order. Run 1 (`001-reference-data`) deletes `INSTRUMENTS`/`get_instrument`, but
`contracts/bars.py` imports them, so run 1 is not buildable alone. `domain/instruments.py` must be
removed when `domain/instruments/` is created (same name). `domain/sessions.py` moves to
`domain/calendar/` and `domain/tests/test_sessions.py` imports `domain.sessions`. `domain/bar_quality/`
is used by run 5 but no run names it (run 2 is "status rules"). Fix: assign each file move and its
test move to the run that deletes the old file; assign `bar_quality` to run 2. Blocks: yes.

B3. Technical risk, Contracts / write path. NATS default `max_payload` is 1 MB
(https://docs.nats.io/running-a-nats-service/configuration, undated). A bar in JSON is about 190 bytes,
so one message holds about 5,000 bars. A year of MNQ is about 350,000 minute bars. The plan's "batch
is all or nothing, also across files" cannot fit one message. Fix: define the batch as one message with
a max bar count derived from `max_payload` (caller splits by range), or define a staged multi-message
batch with a commit message. Raising `max_payload` in `infra/nats/nats.conf` alone does not cover a year.
Also state the caller's request timeout; nats-py's default was not confirmed. Blocks: yes.

B4. Risks / Storage. "Generations write new files and never overwrite, which avoids it" is wrong for
deletion. Old files are still deleted, and on Windows deleting a file another process has open fails
(https://www.python.org/pipermail/python-list/2017-March/870368.html, 2017). The spec's rule "removed
only when no generation in use lists them" is also undefined: the service cannot see external readers.
Fix: name a retention rule (keep last N generations, or a reader lease), delete best-effort with retry
at next start, and make AC7 assert deferred deletion, not failure. The manifest switch (`os.replace`)
has the same problem if a reader holds the manifest; add retry. Blocks: yes.

B5. AC13 / Contracts. AC13 requires the report to name the calendar row. `WriteResult` (flags counts)
and `StatusReport` (day status, kind, reason, minute ranges) have no field for it. Fix: add
`calendar_row` (file and row key) to the calendar_mismatch detail in `WriteResult` and to the day
entry in `StatusReport`. Blocks: yes (the AC cannot be met by the messages as written).

B12. Constitution conflicts (constitution wins, so it must be amended or the plan changed):
(a) `config/market/` is a top-level folder not in the layout ("Root holds only config"; list is
`infra/`, `scripts/`); (b) "Config comes from one TOML file per service" vs several reference TOML
files; (c) `packages/contracts` is defined as bus messages only, but the plan puts Parquet schema,
manifest, reference-file loader (with file I/O) there; (d) "Trading day: 18:00 to 17:00 ET, computed
in domain" vs per-group schedule data; (e) "No OS-specific code outside bridge" vs the lock, which has
no mechanism named. Lines needed: one each for `config/`, shared file formats in contracts, and
calendar-as-data. Blocks: yes for run 1 (the owner must approve the constitution change).

## Non-blocking, fix before the run that owns it

B6. Rules, one source. Reject checks are split: OHLC and tick in `validate_bar` (contracts),
whole-minute `ts`, duplicate-in-batch, outside contract life, final-before-close and the 5% guard in
`services/bar_store/write/`. The 5% guard is a rule in the service, not in `domain`. Fix: one pure
`domain` module for batch and contract checks; contracts only structural checks. Owner: runs 2 and 5.

B7. Lock (run 4). No mechanism named. A PID file cannot tell a dead Windows PID reliably; `filelock`
is a new dependency not in the stack, so it is a `SUGGEST:` for the owner. A stale-lease timeout delays
AC8. Decide before run 4.

B8. Write path context (run 5). Flags need prior bars: median of last 60 bars, previous bar of the
segment, stale runs across batches, 20-day minute median. The plan names no context reader and no
rule for whether flags are fixed at write time or recomputed when neighbours change. Fix: name the
context read in `write/` and state the rule.

B9. Concurrency (run 4 and 5). Blocking pyarrow/DuckDB calls inside the NATS handler stall the loop,
and two batches can race on generation numbers. Fix: one write queue (one writer at a time), storage
calls in a worker thread.

B10. DuckDB file list (run 4). `read_parquet` with a list: DuckDB docs say `allow_empty` exists from 2.0;
older versions error on an empty match (https://duckdb.org/docs/2.0/data/multiple_files/overview,
undated). Readers must not call it with zero files. Schema drift across generations needs
`union_by_name`. Hive partition columns vs the in-file `symbol` column must be stated. File count grows
with every batch and no compaction is planned. Fix: pin DuckDB, state these, add a compaction rule.

B11. Performance (run 5). Pure-Python per-bar rules on about 350k bars per contract-year (about 52M
bars for 10 symbols x 15 years) may be slow. The plan has no budget and no benchmark. Fix: add a
benchmark task with a target before any Rust decision (constitution rule). Status must stay interval
arithmetic, not per-minute loops.

B13. Standard. `services/bar_store/tables/` holds five subjects (fetch records, corrections, load log,
final marks, known gaps); `write/` and `queries/` are activity folders; `domain/instruments/` mixes
registry, expiry rules and contract generation. Split by subject. The storage format of the small
tables is not stated (engine, file format). Also `bar_status` may exceed 400 lines; plan a split.

B14. Migrations. `storage/migrations` is named but there is no numbering, no first migration in run 4,
and no stated location for the storage version (manifest or separate). Fix: name `0001` in run 4.

B15. Dependencies. `polars` is listed but no module uses it. Drop it or name the use. Pin versions.

B16. Holidays. The plan says CME pages could not be opened. AC15 needs a `holiday_closed` and an
`early_close` row in fixtures; AC19 needs a holiday next to a third-last-business-day. Name which rows
are checked; contract generation for an undeclared year must fail, not guess.

B17. Test mapping gaps. AC16: only a registry test, no store write or status test with a made-up
symbol. AC18: only loader tests, no service start refusal test. AC23: known-gap write and fill time has
no named test. AC25: JSON logs have no module and no test. The "fake bus" for AC1-AC5 has no file.

Verdict: ok with changes. Blocking: B1, B2, B3, B4, B5, B12.

Sources:
- https://docs.nats.io/running-a-nats-service/configuration (undated, read via search)
- https://duckdb.org/docs/2.0/data/multiple_files/overview (DuckDB 2.0 docs, undated)
- https://www.python.org/pipermail/python-list/2017-March/870368.html (2017)
