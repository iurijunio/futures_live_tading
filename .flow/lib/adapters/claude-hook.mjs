// Claude Code PreToolUse hook. A session that is a known worker of the current run gets its role's rules;
// any other session is the coordinator.
import { readFileSync } from "node:fs";
import { checkCoordinatorCommand, checkSecretPath, checkWorkerCall, checkWritePath } from "../guard/rules.mjs";
import { readCurrentRun, roleOfTerminal } from "../run/current-run.mjs";

const { tool_name: tool = "", tool_input: input = {}, cwd } = JSON.parse(readFileSync(0, "utf8"));
const path = input.file_path ?? input.path ?? ""; // Grep passes `path`, Read and Write `file_path`
const isWrite = ["Write", "Edit", "MultiEdit", "NotebookEdit"].includes(tool); // reading global config (e.g. the user's own standards) is free
const root = process.env.CLAUDE_PROJECT_DIR ?? cwd ?? process.cwd();

function workerVerdict() {
  try {
    const role = roleOfTerminal(root, process.env.ORCA_TERMINAL_HANDLE);
    return role ? { role, verdict: checkWorkerCall({ role, run: readCurrentRun(root), command: input.command, path, isWrite }) } : null;
  } catch {
    return null; // swallow: an unreadable run file falls back to the coordinator rules, which still ask on the risky calls
  }
}

const worker = workerVerdict();
const verdict = worker ? worker.verdict : input.command ? checkCoordinatorCommand(input.command) : checkSecretPath(path, "ask") ?? (isWrite ? checkWritePath(path) : null);

if (verdict) {
  console.log(
    JSON.stringify({
      hookSpecificOutput: {
        hookEventName: "PreToolUse",
        permissionDecision: verdict.effect,
        permissionDecisionReason: verdict.reason,
      },
    }),
  );
}
