// Begins a run, in the project folder on its current branch. With `worktree`, a feature gets a separate
// worktree, branch and board column instead.
import { rmSync } from "node:fs";
import { run } from "../proc.mjs";
import { closeRun } from "./close.mjs";
import { COLUMN, setColumn } from "./board.mjs";
import { writeCurrentRun } from "./current-run.mjs";
import { createFeatureWorktree, harnessAdvice, missingHarness, removeFeatureWorktree } from "./feature-worktree.mjs";
import { createRun } from "./new-run.mjs";
import { BASE_BRANCH_CANDIDATES } from "./branches.mjs";
import { pruneRuns } from "./prune.mjs";
import { DOCS_DIR } from "../docs/layout.mjs";
import { runDir, runTempDir } from "./paths.mjs";
import { readState, withBranch, withWorktree, writeState } from "./state.mjs";

function attachWorktree(root, id, worktree, config) {
  const missing = missingHarness(worktree.path, config);
  if (missing.length) throw new Error(harnessAdvice(missing));
  writeCurrentRun(worktree.path, { id, temp: runTempDir(id) }); // the worker's guard reads it from its own cwd
  writeState(root, id, withWorktree(readState(root, id), worktree));
  return worktree;
}

/** The worktree starts from the local HEAD commit, so uncommitted spec docs would be invisible to workers. */
function uncommittedDocs(root) {
  const result = run("git", ["status", "--porcelain", "--", DOCS_DIR], { cwd: root });
  return result.ok && result.stdout.length > 0;
}

function abandon(root, id, worktree, error) {
  closeRun(root, id);
  rmSync(runDir(root, id), { recursive: true, force: true });
  const leftover = worktree ? removeFeatureWorktree(root, worktree) : "";
  throw new Error([error.message, leftover].filter(Boolean).join("\n"));
}

/** The harness never creates or switches branches here: it records and shows the one in use. */
function beginInFolder(root, id, kind) {
  const branch = run("git", ["branch", "--show-current"], { cwd: root }).stdout?.trim() ?? "";
  if (branch) writeState(root, id, withBranch(readState(root, id), branch));
  const where = branch ? `on branch ${branch}` : "no git branch";
  const advice = BASE_BRANCH_CANDIDATES.includes(branch) ? `warning: the project folder is on ${branch}; suggest a feature branch to the user before starting` : "";
  return [`run ${id} (${kind}) created in the project folder, ${where}; temp: ${runTempDir(id)}`, advice].filter(Boolean).join("\n");
}

/** An optional step: a failure is shown, not thrown. */
function pruned(root, id) {
  try {
    return pruneRuns(root, id);
  } catch (error) {
    return `old runs not removed: ${error.code ?? "unknown error"}`;
  }
}

function beginInWorktree(root, id, config) {
  let worktree;
  try {
    worktree = createFeatureWorktree(root, id);
    attachWorktree(root, id, worktree, config);
    const warning = setColumn(root, worktree.selector, COLUMN.todo);
    return [`run ${id} (feature) created; worktree: ${worktree.path}; temp: ${runTempDir(id)}`, warning].filter(Boolean).join("\n");
  } catch (error) {
    return abandon(root, id, worktree, error);
  }
}

/** Returns a one-line description. A failed worktree leaves no active run behind. */
export function beginRun(root, id, kind, config, { worktree = false } = {}) {
  if (worktree && kind === "bugfix") throw new Error("a bugfix runs in the project folder; --worktree is for features");
  if (worktree && uncommittedDocs(root)) throw new Error("docs/ has uncommitted changes; commit the spec, plan and tasks first (the worktree starts from the last local commit)");
  const effective = createRun(root, id, kind);
  const line = worktree ? beginInWorktree(root, id, config) : beginInFolder(root, id, effective);
  return [line, pruned(root, id)].filter(Boolean).join("\n");
}
