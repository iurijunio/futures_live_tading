NOTE: the required path `needlefish/.flow/runs/bar-store-write/review-report.md` refused the write
(`Permission denied: edit`; this session may only write under this worktree's `.flow/runs/`), so the
report is delivered in this message and kept at `bar-store-write/.flow/runs/bar-store-write/review-report.md`.
Same reason the report cannot be reviewed from that path: `uv run pytest`, `uv run ruff check .` and
`uv run ruff format --check .` were refused too (`Permission denied: shell`), so the only command I
could run is `node .flow/lib/cli.mjs check`, quoted below. Timings are the implementer's; every number
derived from them is labelled inference.

VERDICT: fail
EVIDENCE: `node .flow/lib/cli.mjs check` -> `check ok` + `warnings, not blocking (a real constant gets
static-ok: <reason> on its line): services/bar_store/src/bar_store/config.py:10 - fixed host (and port):
take it from configuration`.
BLOCKING:
- services/bar_store/tests/benchmark/test_write_benchmark.py:23 - `BARS_PER_DAY = 300` and line 51 stop the bar loop after the first 300 minutes of a ~1,320-minute session, so the measured "contract-year" holds 67,500 bars instead of ~340,000 and cannot prove the 5-minute limit. Send every `expected_minutes` bar of each trading day and drop the truncation.
- services/bar_store/tests/benchmark/test_write_benchmark.py:80-86 - the "one-day batch" timing re-sends bars that are all already stored, and `apply_one` (batch_write/plan.py:66-89) returns before writing for unchanged bars, so 0.221 s times the cheapest path on a store 5x too small, not the 1 s limit. Time a batch of ~1,320 new bars for the last day at the end of the year.
- services/bar_store/src/bar_store/batch_write/state.py:87 -> batch_write/writer.py:116 -> storage/store.py:56 - each accepted batch rebuilds every table from pylist and `write_generation` rewrites the whole symbol-year file, so cost follows rows already stored, not the batch size; from the implementer's 34.628 s over 225 batches of 300 bars (~4.5 us per stored row per commit) the last 1,320-bar insert into a ~340,000-row year lands near 1.4-1.6 s, over the 1 s limit (inference, not measured). Commit only the touched symbol-year file, or append a delta file per commit, then re-measure.
MINOR:
- services/bar_store/src/bar_store/batch_write/context.py:81 - `_continues` repeats domain's private run-continuity predicate (packages/domain/src/domain/bar_quality/flags.py::_initial_stale_run), so the stale rule has two homes; export it from `domain` and call it here.
- services/bar_store/src/bar_store/batch_write/plan.py:101 - hardcodes `config/market/holidays/{group}.toml`, a second copy of the reference layout that `contracts.reference` owns; take the path from the calendar group object.
- services/bar_store/src/bar_store/batch_write/writer.py:178-192 - sets `changed_at` only while it is still unset, so a second insert or correction on an already-reopened final day keeps the first timestamp; set it on every changed day.
- services/bar_store/tests/batch_write/test_write.py:64 - asserts `["corrected"]` on a bar that had no flags, so nothing proves a correction recomputes that bar's flags; store an `outlier` bar, correct it to a normal value and assert the flag is gone.
- services/bar_store/tests/batch_write/test_write.py:40 - asserts `second.generation == first.generation + 1`: an unchanged re-send still commits a generation and rewrites every file (AC2 holds because one row per bar remains, but the no-op re-send is not free, and it is the path the benchmark times).
- services/bar_store/tests/test_startup.py:8 - only a broken `instruments.toml` row is covered; AC18 also names the calendar file, and a bad row in `config/market/holidays/*.toml` is untested.
SUGGEST:
- Add a pytest scan (like AC17's symbol scan) that fails when `config/market/` or a holidays file path appears outside `packages/contracts`, so the duplicated layout cannot return.
- Fix the reviewer profile: `.flow/config.json` lists `uv run pytest`, `uv run ruff check .` and `uv run ruff format --check .` as the project checks, but `.opencode/agents/reviewer.md` denies every shell command except `git` and `node`, and denies writes outside this worktree's `.flow/runs/`, so a review can neither run the gate nor write the report where the flow reads it. Allow `<uv.exe> run *` and the run folder on the coordinator's checkout for the reviewer role.
