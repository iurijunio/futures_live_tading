// Begins a run. A feature gets its own branch in the project folder; with `worktree`, a separate
// worktree and board column instead. A bugfix stays on the current branch.
import { rmSync } from "node:fs";
import { run } from "../proc.mjs";
import { closeRun } from "./close.mjs";
import { COLUMN, setColumn } from "./board.mjs";
import { writeCurrentRun } from "./current-run.mjs";
import { createFeatureWorktree, harnessAdvice, missingHarness, removeFeatureWorktree, startFeatureBranch } from "./feature-worktree.mjs";
import { createRun } from "./new-run.mjs";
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

function beginOnBranch(root, id) {
  try {
    const { branch, from } = startFeatureBranch(root, id);
    writeState(root, id, withBranch(readState(root, id), branch));
    return `run ${id} (feature) created; branch: ${branch} (${from === branch ? "continued" : `from ${from}`}) in the project folder; temp: ${runTempDir(id)}`;
  } catch (error) {
    return abandon(root, id, null, error);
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

/** Returns a one-line description. A failed branch or worktree leaves no active run behind. */
export function beginRun(root, id, kind, config, { worktree = false } = {}) {
  if (worktree && kind === "bugfix") throw new Error("a bugfix runs in the project folder; --worktree is for features");
  if (worktree && uncommittedDocs(root)) throw new Error("docs/ has uncommitted changes; commit the spec, plan and tasks first (the worktree starts from the last local commit)");
  const effective = createRun(root, id, kind);
  if (effective !== "feature") return `run ${id} (bugfix) created; temp: ${runTempDir(id)}`;
  return worktree ? beginInWorktree(root, id, config) : beginOnBranch(root, id);
}
