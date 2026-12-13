// Branch and worktree situation after a run: facts read from git, plus the next step for each branch.
// Reports only. Merge, removal and push are done by the user's decision.
import { run } from "../proc.mjs";
import { FLOW_DIR } from "./paths.mjs";
import { FEATURE_BRANCH_PATTERN, FEATURE_BRANCH_PREFIX, featureBranch, removeWorktreeCommand, worktreeSelector } from "./feature-worktree.mjs";

const git = (cwd, ...args) => {
  const result = run("git", args, { cwd });
  return result.ok ? result.stdout : null;
};
export const BASE_BRANCH_CANDIDATES = ["main", "master"];
// In the project folder the run's own files under .flow are expected to be uncommitted.
const WITHOUT_RUN_FILES = ["--", ".", `:(exclude)${FLOW_DIR}`];
const lines = (text) => (text ?? "").split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
const count = (cwd, range) => Number(git(cwd, "rev-list", "--count", range) ?? 0);
const branchName = (line) => line.replace(/^[*+]\s*/, ""); // `git branch` marks the current and checked-out ones; --format cannot be quoted safely on Windows

/** Worktree path per branch, from `git worktree list --porcelain`. */
export function parseWorktrees(text) {
  const byBranch = {};
  for (const block of text.split(/\r?\n\r?\n/)) {
    const path = /^worktree (.+)$/m.exec(block)?.[1];
    const branch = /^branch refs\/heads\/(.+)$/m.exec(block)?.[1];
    if (path && branch) byBranch[branch] = path;
  }
  return byBranch;
}

/** The branch features merge into: the current one, unless the project folder sits on a feature branch. */
function baseBranch(root, current) {
  if (!current.startsWith(FEATURE_BRANCH_PREFIX)) return current;
  return BASE_BRANCH_CANDIDATES.find((name) => git(root, "rev-parse", "--verify", "--quiet", `refs/heads/${name}`) !== null) ?? null;
}

function featureFacts(root, name, { base, current, paths, merged }) {
  const checkedOut = name === current;
  const path = checkedOut ? null : paths[name] ?? null; // the project folder is not a worktree to remove
  const folder = checkedOut ? root : path;
  return {
    name, path, checkedOut,
    merged: merged.has(name),
    ahead: count(root, `${base}..${name}`),
    dirty: folder ? lines(git(folder, "status", "--porcelain", ...(checkedOut ? WITHOUT_RUN_FILES : []))).length > 0 : false,
  };
}

/** Facts about the base branch and every feature branch. `problem` is set when git cannot answer. */
export function collectBranchFacts(root) {
  if (git(root, "rev-parse", "--git-dir") === null) return { problem: "not a git repository" };
  const current = git(root, "branch", "--show-current")?.trim();
  if (!current) return { problem: "the project folder has a detached HEAD, so there is no base branch to compare with" };
  const base = baseBranch(root, current);
  if (!base) return { problem: `the project folder is on ${current} and there is no main or master branch to compare with` };
  const paths = parseWorktrees(git(root, "worktree", "list", "--porcelain") ?? "");
  const merged = new Set(lines(git(root, "branch", "--merged", base, "--list", FEATURE_BRANCH_PATTERN)).map(branchName));
  const unpushed = git(root, "rev-parse", `${base}@{u}`) ? count(root, `${base}@{u}..${base}`) : 0;
  const features = lines(git(root, "branch", "--list", FEATURE_BRANCH_PATTERN)).map(branchName)
    .map((name) => featureFacts(root, name, { base, current, paths, merged }));
  return { base, current, unpushed, features };
}

const baseLine = ({ base, current, unpushed }) =>
  `base: ${base}${current && current !== base ? ` (the project folder is on ${current})` : ""}${unpushed ? `, ${unpushed} commit(s) not pushed (push only if the user asks)` : ""}`;

function featureLine(feature, base, runId) {
  const mark = runId && feature.name === featureBranch(runId) ? " (this run)" : "";
  return `- ${feature.name}${mark}: ${nextStep(feature, base)}`;
}

function nextStep({ name, path, checkedOut, merged, ahead, dirty }, base) {
  const remove = path ? removeWorktreeCommand(worktreeSelector(path)) : `git branch -d ${name}`;
  const leave = checkedOut ? `git switch ${base}, ` : "";
  if (dirty) return `uncommitted changes in ${path ?? "the project folder"}; commit or discard them before merging`;
  if (merged) return `already in ${base}; only when the feature is finished, remove with: ${leave}${remove}`;
  return `${ahead} commit(s) ahead of ${base}; ${checkedOut ? leave : `from ${base}: `}git merge --no-ff ${name}, then ${remove}`;
}

/** One line per branch with the next step; `runId` marks the run that just closed. */
export function formatBranches(facts, runId = null) {
  if (facts.problem) return `branches: ${facts.problem}`;
  const rest = facts.features.length ? facts.features.map((feature) => featureLine(feature, facts.base, runId)) : ["no feature branches"];
  return [baseLine(facts), ...rest].join("\n");
}

/** Never throws: the report is an extra after close, not part of it. */
export function branchesReport(root, runId) {
  try {
    return formatBranches(collectBranchFacts(root), runId);
  } catch (error) {
    return `branches: could not read git (${error.message})`;
  }
}
