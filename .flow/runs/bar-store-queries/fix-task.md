# Fix: bar-store-queries review

## Goal
Fix the blocking item and all six minor items of `.flow/runs/bar-store-queries/review-report.md`.

1. Reads cost what the request needs. `last_ts` and `status` read the bars with DuckDB through the
   `contracts.bar_files` manifest helper, filtered to the requested contract (symbol + expiry) and
   days, plus, for `market_wide_gap`, the other symbols of the calendar group on those days only.
   No `TableState.load` of the whole store on the query path; small tables read the same way. All of
   one request uses one manifest generation.
2. Per-day work is bounded: only days in `[first, last]` and the contract life are computed; no
   `market_wide_gap` check where the result cannot be used; the group check reads each other symbol
   once per request, not once per day.
3. Reply size (plan.md, "Contracts", coordinator decision): answer days in date order and stop before
   the encoded reply would pass 1 MB; the caller asks again from the next day. Document it in the
   README. Test with a fragmented year.
4. `OSError` (including `FileNotFoundError`) on the query path replies `storage_failure`; every request
   gets a reply.
5. The contract life check comes from `domain.bar_status` (export it); no copy in the service.
6. Query rejections log `query_rejected`, not `write_rejected`.
7. Read benchmark: build one realistic contract-year (every expected minute of every trading day, a
   second group symbol for the same days) by writing files directly through the storage layer, not
   through 225 bus batches, then time one `bar_store.status` request for the year and one `last_ts`.
   Limits: status under 5 s, `last_ts` under 0.5 s, reply under 1 MB. Print the times and size.
   The test must take under 30 s in total.

## Files
`services/bar_store/`, and `packages/domain/src/domain/bar_status/` (export only) with its tests.

## Limits
- Same limits as `docs/features/004-bar-store/tasks/008-status-queries.md`; message formats unchanged.

## Done when
- `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` pass.
- The read benchmark meets its limits, with the numbers in the report.
