# Review: bar-store-queries (task 008-status-queries)

Review the uncommitted changes in this checkout (`git diff` plus untracked files) against the task
`docs/features/004-bar-store/tasks/008-status-queries.md`, the spec
`docs/features/004-bar-store/spec.md` (Status section, AC20-AC25), the plan and
`docs/constitution.md`. Ignore the untracked `.flow/` files. Report blocking and minor problems
separately.

Your profile may refuse `uv run`; if it does, do not work around it: the coordinator runs the checks.
Review by reading the code and tests, and use `node .flow/lib/cli.mjs check`. If the report cannot be
written to the coordinator's run folder, write it under this worktree's `.flow/runs/<run>/` and say so.

Check in particular:
- Reads go only through the manifest helper of `contracts.bar_files` (one generation per request,
  stable during a concurrent commit); no direct folder scan.
- All status logic is `domain.bar_status`; the service only loads data and maps to the task 005
  messages; message formats unchanged.
- `last_ts` per contract (symbol + expiry); none for an empty contract; no float prices.
- `market_wide_gap` uses every symbol of the calendar group from the registry, read for the same
  day; one symbol of a group alone never yields it.
- Report covers every day of the requested range with no holes, including `unknown_calendar`,
  `unverified_calendar`, `closed`, final days with known gaps and fill times, and the calendar row
  for `calendar_mismatch` bars.
- A report for one contract-year answers inside the 30 s reply timeout and stays under 1 MB (estimate
  the size of a full year's reply from the message types).
- README accurate (config keys, subjects, how to run); no symbol in code; `.flow/code-standards.md`.
