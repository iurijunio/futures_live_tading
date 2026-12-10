// Orca board column of a feature worktree. Failures are reported, never hidden, and never stop the flow.
import { run, tail } from "../proc.mjs";

export const COLUMN = { todo: "todo", building: "in-progress", review: "in-review", done: "completed" };
const STAGE_COLUMN = { implement: COLUMN.building, review: COLUMN.review, fix: COLUMN.building };

/** Returns "" on success, or one warning line. */
export function setColumn(root, selector, column) {
  const result = run("orca", ["worktree", "set", "--worktree", selector, "--workspace-status", column], { cwd: root });
  return result.ok ? "" : `board: could not move to "${column}": ${tail(result.output, 1)}`;
}

export const columnForStage = (stage) => STAGE_COLUMN[stage] ?? null;
