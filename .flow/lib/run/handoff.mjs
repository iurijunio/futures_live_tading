// .flow/handoff.md: where the last run stopped, for the next session. Rewritten at every close.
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

export function writeHandoff(root, id) {
  const state = readState(root, id);
  const stages = Object.keys(STAGES).map((stage) => `- ${stage}: ${verdictOf(root, id, stage)}`);
  const lines = [
    `# Handoff: run ${id} (${state.kind})`,
    state.worktree ? `Worktree: ${state.worktree.path} (branch ${featureBranch(id)})` : "No worktree (bugfix).",
    ...stages,
    "Next: read docs/memory.md, ask the user about the branches `close` listed (merge, remove, commit), then `learn`.",
  ];
  writeFileSync(join(root, HANDOFF_FILE), `${lines.join("\n")}\n`);
  return `handoff written: ${HANDOFF_FILE}`;
}
