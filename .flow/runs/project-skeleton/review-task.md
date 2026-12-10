# Review: project-skeleton

## Goal
Review the uncommitted changes in the feature worktree `C:/Users/mrRobot/orca/workspaces/futures_live_tading/project-skeleton`
against the spec and the standards. The docs are not in that worktree; read them from
`C:/Users/mrRobot/orca/workspaces/futures_live_tading/bichir/docs/` (spec and plan under
`features/001-project-skeleton/`, plus `constitution.md`) and `.flow/code-standards.md`.

## Check
- AC1-AC8 from the spec, each with evidence (run `uv run pytest`, `uv run ruff check .`,
  `uv run ruff format --check .` yourself).
- Trading-day logic: DST switch days (March and November), Sunday 18:00 NY open, 17:00-18:00 break,
  Saturday, a time exactly at 18:00 and 16:59. Uses `zoneinfo`, no fixed offsets.
- Prices: int64 x100, no float anywhere in contracts; off-tick prices rejected (MGC 0.10 grid).
- `domain` imports nothing from `contracts`, network or clock.
- Contracts: one module owns the bar format; unknown `schema_version` raises a typed error.
- Dependencies pinned; only msgspec, tzdata, ruff, pytest. No service folders, no `bridge/`.
- File and function size limits, no swallowed exceptions, English only.

## Limits
- Do not edit files. Report only.

## Done when
- Report with VERDICT, EVIDENCE (commands and output), BLOCKING and MINOR items.
