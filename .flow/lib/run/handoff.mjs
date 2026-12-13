// .flow/handoff.md: how the last run closed, for the next session. Rewritten at every close.
// It holds no git state that can go stale: `branches` reads that live.
import { existsSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { readReport } from "../report/report.mjs";
import { featureBranch } from "./feature-worktree.mjs";
import { FLOW_DIR, reportPath } from "./paths.mjs";
import { STAGES } from "./stages.mjs";
import { readState } from "./state.mjs";

export const HANDOFF_FILE = `${FLOW_DIR}/handoff.md`;

function verdictOf(root, id, stage) {
  const path = reportPath(root, id, stage);
  if (!existsSync(path)) return "not run";
  try {
    return readReport(path).verdict;
  } catch {
    return "unreadable"; // swallow: a malformed report must not stop the close
  }
}

function whereLine(state, id) {
  if (state.worktree) return `Worktree: ${state.worktree.path} (branch ${featureBranch(id)})`;
  return state.kind === "feature" ? `Branch ${state.branch ?? featureBranch(id)} in the project folder.` : "Bugfix in the project folder.";
}

export function writeHandoff(root, id) {
  const state = readState(root, id);
  const stages = Object.keys(STAGES).map((stage) => `- ${stage}: ${verdictOf(root, id, stage)}`);
  const lines = [
    `# Handoff: run ${id} (${state.kind})`,
    whereLine(state, id),
    ...stages,
    "Written at close. Branches may have changed since: run `branches` for their current state.",
  ];
  writeFileSync(join(root, HANDOFF_FILE), `${lines.join("\n")}\n`);
  return `handoff written: ${HANDOFF_FILE}`;
}
