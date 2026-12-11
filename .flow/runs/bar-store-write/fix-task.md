# Fix: bar-store-write review

## Goal
Fix the three blocking items and all six minor items of `.flow/runs/bar-store-write/review-report.md`.

1. Write cost follows the batch, not the stored size. A commit rewrites only the symbol-year files
   the batch touches (still whole files, new generation, as task 006 requires) and copies the
   manifest entries of every other file unchanged. Stored rows stay in Arrow tables (read the touched
   file, merge the batch with Arrow/compute, write it); no rebuild of stored rows through Python
   lists. Small tables are rewritten only when the batch changes them.
2. A resend with nothing new or changed commits nothing: same generation, no file written (update
   the AC2 test).
3. Realistic benchmark: every expected minute of every trading day of one contract-year (about
   340,000 bars) in daily batches, then a final batch of one day of new bars (about 1,320) at the
   end of the year, timed separately. Limits: total under 5 minutes, that last batch under 1 s.
   Print the total, the last batch time and the slowest batch time; report them.
4. Minor items: export the stale-run continuity rule from `domain.bar_quality` and call it (no copy
   in the service); take the holidays path from `contracts.reference`, not a hardcoded layout; set
   `changed_at` on every insert or correction on a final day (not only the first); a correction test
   that removes an `outlier` flag; a start-up test with a broken holidays row.

## Files
`services/bar_store/`, and `packages/domain/src/domain/bar_quality/` (export only) with its tests.

## Limits
- Same limits as `docs/features/004-bar-store/tasks/007-write-path.md` and the storage rules of
  task 006 (atomic generation commit, manifest switch, retention).

## Done when
- `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` pass.
- The benchmark meets both limits on this machine with the times printed in the report.
