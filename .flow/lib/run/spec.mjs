// Wraps the coordinator's task text with the fixed obligations of every worker.
import { REPORT_SHAPE } from "../report/report.mjs";
import { FLOW_CLI, FLOW_DIR, RUN_TEMP_LABEL, STANDARDS_FILE, reportPath, runTempDir } from "./paths.mjs";

export function buildSpec(root, id, stage, task, roleText = "") {
  return `${roleText ? `${roleText.trim()}\n\n` : ""}${task.trim()}

## Obligations
- Follow ${FLOW_DIR}/${STANDARDS_FILE}. Before reporting, run \`${FLOW_CLI} check\`: the implementer fixes what it lists, the reviewer
  reports it as BLOCKING.
- Use the project's existing stack and tooling. Do not add a runtime, language, server or dependency
  that the project does not already use; if you think one is needed, put it under SUGGEST and ask.
- Do not delegate, open subagents, commit or push.
- In the report and in files, write paths relative to the project root (the temp folder as \`${RUN_TEMP_LABEL}\`): absolute paths expose the owner's name.
- Every temporary file, log, server or browser profile goes in ${runTempDir(id)} and nowhere else.
  Stop every process you started before you report.
- Write your report to ${reportPath(root, id, stage)} in exactly this shape:

${REPORT_SHAPE}

- Then send worker_done once, with the ids from your dispatch prompt (read them with
  \`orca orchestration brief --dispatch <id>\` if missing), and end your turn without a chat summary:
  orca orchestration send --type worker_done --subject "<pass|fail>" --body "<report path>" --task-id <task id> --dispatch-id <dispatch id> --outcome <succeeded|failed>
`;
}
