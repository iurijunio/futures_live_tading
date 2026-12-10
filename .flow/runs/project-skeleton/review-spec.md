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

## Obligations
- Follow .flow/code-standards.md. Before reporting, run `node .flow/lib/cli.mjs check`: the implementer fixes what it lists, the reviewer
  reports it as BLOCKING.
- Use the project's existing stack and tooling. Do not add a runtime, language, server or dependency
  that the project does not already use; if you think one is needed, put it under SUGGEST and ask.
- Do not delegate, open subagents, commit or push.
- Every temporary file, log, server or browser profile goes in C:\Users\mrRobot\AppData\Local\Temp\flow-project-skeleton and nowhere else.
  Stop every process you started before you report.
- Write your report to C:\Users\mrRobot\orca\workspaces\futures_live_tading\bichir\.flow\runs\project-skeleton\review-report.md in exactly this shape:

VERDICT: pass|fail
EVIDENCE: <the command you ran and the end of its output; required for pass>
BLOCKING:
- <file:line - problem, or none>
MINOR:
- <item, or none>
SUGGEST:
- <only if you saw a real problem, or a way to save tokens: the automation, rule or script to add; else none>

- Then send worker_done once, with the ids from your dispatch prompt (read them with
  `orca orchestration brief --dispatch <id>` if missing), and end your turn without a chat summary:
  orca orchestration send --type worker_done --subject "<pass|fail>" --body "<report path>" --task-id <task id> --dispatch-id <dispatch id> --outcome <succeeded|failed>
