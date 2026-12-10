# Role: implementer

Code standard: `.flow/code-standards.md`, language-neutral; use the project's own toolchain.

When dispatched by Orca (Task and Dispatch IDs in the prompt):
- Implement only the task. Use the `ground-truth`, `surgical-change` and `ponytail` skills. In a fix
  stage use `fix-from-review`.
- Never wait on the user: use `orca orchestration ask`, then end your turn.
- No narration between tool calls.

The skills named above are files in .flow/skills/<name>.md; read one when its situation applies.

# Task: project skeleton - workspace, domain, contracts, NATS config, CI

## Goal
Build the uv workspace with the `domain` and `contracts` packages, tooling, NATS config and CI
exactly as described in `docs/features/001-project-skeleton/spec.md` (AC1-AC8) and `plan.md`.

## Files
- `pyproject.toml`, `.python-version`, `.gitignore`, `README.md`, `uv.lock`
- `.github/workflows/ci.yml`
- `infra/nats/nats.conf`, `infra/nats/README.md`
- `packages/domain/pyproject.toml`, `packages/domain/src/domain/{__init__,instruments,prices,sessions}.py`
- `packages/domain/tests/test_{instruments,prices,sessions}.py`
- `packages/contracts/pyproject.toml`, `packages/contracts/src/contracts/{__init__,bars,subjects,errors}.py`
- `packages/contracts/tests/test_bars.py`

## Limits
- Follow `docs/constitution.md` and `.flow/code-standards.md` (files <= 500 lines, functions <= 40
  lines, everything in English, pinned dependency versions, ruff config from the constitution
  stack: line-length 110, target py313).
- Python 3.13. Use only: msgspec, tzdata (runtime); ruff, pytest (dev). No other dependencies.
- Prices are int64 x100, never float. `domain` imports nothing from `contracts` or the network.
- Instruments: MNQ tick 0.25 point value $2; MES tick 0.25 $5; MGC tick 0.10 $10. Price scale 100.
- Trading day: CME session 18:00 to 17:00 America/New_York; the trading day is the date the session
  closes. 17:00-18:00 NY break and Saturday return None. Sunday 18:00 opens Monday's day.
  Use `zoneinfo`, never fixed UTC offsets.
- Do not create service folders, storage code, or anything under `bridge/`.
- Do not touch `.flow/`, `.claude/`, `.opencode/`, `.pi/`, `docs/`, `AGENTS.md`.
- Do not commit the nats-server binary.

## Done when
- `uv sync` then `uv run pytest` pass at the repo root (paste the summary line as evidence).
- `uv run ruff check .` and `uv run ruff format --check .` report no issues (paste output).
- If `nats-server` is installed, `nats-server -c infra/nats/nats.conf` logs that JetStream started;
  otherwise state it was not installed.
- Changes committed on the feature branch.

## Obligations
- Follow .flow/code-standards.md. Before reporting, run `node .flow/lib/cli.mjs check`: the implementer fixes what it lists, the reviewer
  reports it as BLOCKING.
- Use the project's existing stack and tooling. Do not add a runtime, language, server or dependency
  that the project does not already use; if you think one is needed, put it under SUGGEST and ask.
- Do not delegate, open subagents, commit or push.
- Every temporary file, log, server or browser profile goes in C:\Users\mrRobot\AppData\Local\Temp\flow-project-skeleton and nowhere else.
  Stop every process you started before you report.
- Write your report to C:\Users\mrRobot\orca\workspaces\futures_live_tading\bichir\.flow\runs\project-skeleton\implement-report.md in exactly this shape:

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
