# Review: skeleton-minors

Review the uncommitted changes in this checkout (`git diff`) against the task below. Ignore the
untracked `.flow/` files. Report blocking problems and minor ones separately, with evidence from
commands you ran.

Check in particular: the wire format of `BarMessage` is unchanged; `decode_bar` raises the typed error
for another version regardless of shape and still raises `msgspec.ValidationError` for malformed
current-version or non-JSON payloads; edits in `packages/domain` made for ruff change no behaviour;
every `noqa` has a reason; the Linux commands in the NATS README are correct (the release URL exists).

---
# Bugfix: project-skeleton review minors

## Goal
1. `packages/contracts/src/contracts/bars.py`:
   - `decode_bar` checks `schema_version` BEFORE decoding into `BarMessage`, so a payload with another
     version and a different shape raises `UnknownSchemaVersionError`, not `msgspec.ValidationError`.
     A malformed payload of the current version still raises `msgspec.ValidationError`.
   - `encode_bar` raises `UnknownSchemaVersionError` when `bar.schema_version != SCHEMA_VERSION`.
   - Add a docstring stating the units: `ts` is the bar open time in UTC epoch nanoseconds;
     `open`/`high`/`low`/`close` are int64 prices x100.
2. `pyproject.toml`: add the owner's ruff lint config and make the repo pass it:
   ```toml
   [tool.ruff.lint]
   select = ["E", "F", "W", "I", "N", "B", "BLE", "S110", "SIM", "UP", "PL", "RUF"]

   [tool.ruff.lint.pylint]
   max-args = 5
   max-statements = 30
   max-branches = 10
   ```
   Fix violations in the code. `noqa` only with a written reason on the same line.
3. `infra/nats/README.md`: add a concrete Linux install and run example (download a pinned release
   from GitHub, put the binary on PATH, start it with `infra/nats/nats.conf`).

## Files
The three above, `packages/contracts/tests/test_bars.py` (tests for the new decode and encode
behaviour), and any file ruff flags.

## Limits
No new dependencies, no behaviour change beyond the above, no change to the wire format.

## Done when
- `uv run pytest`, `uv run ruff check .` and `uv run ruff format --check .` all pass.
- New tests cover: other version with a different shape on decode; non-current version on encode.
- `uv` may not be on PATH: `%APPDATA%/Python/Python313/Scripts/uv.exe`.

## Obligations
- Follow .flow/code-standards.md. Before reporting, run `node .flow/lib/cli.mjs check`: the implementer fixes what it lists, the reviewer
  reports it as BLOCKING.
- Use the project's existing stack and tooling. Do not add a runtime, language, server or dependency
  that the project does not already use; if you think one is needed, put it under SUGGEST and ask.
- Do not delegate, open subagents, commit or push.
- Every temporary file, log, server or browser profile goes in C:\Users\mrRobot\AppData\Local\Temp\flow-skeleton-minors and nowhere else.
  Stop every process you started before you report.
- Write your report to C:\Users\mrRobot\Documents\Neturna\futures_live_tading\.flow\runs\skeleton-minors\review-report.md in exactly this shape:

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
