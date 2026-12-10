// Branch and worktree situation after a run: facts read from git, plus the next step for each branch.
// Reports only. Merge, removal and push are done by the user's decision.
import { run } from "../proc.mjs";
import { FEATURE_BRANCH_PATTERN, featureBranch, removeWorktreeCommand, worktreeSelector } from "./feature-worktree.mjs";

const git = (cwd, ...args) => {
  const result = run("git", args, { cwd });
  return result.ok ? result.stdout : null;
};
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

/** Facts about the base checkout and every feature branch. `problem` is set when git cannot answer. */
export function collectBranchFacts(root) {
  if (git(root, "rev-parse", "--git-dir") === null) return { problem: "not a git repository" };
  const base = git(root, "branch", "--show-current");
  if (!base) return { problem: "the project folder has a detached HEAD, so there is no base branch to compare with" };
  const paths = parseWorktrees(git(root, "worktree", "list", "--porcelain") ?? "");
  const merged = new Set(lines(git(root, "branch", "--merged", base, "--list", FEATURE_BRANCH_PATTERN)).map(branchName));
  const features = lines(git(root, "branch", "--list", FEATURE_BRANCH_PATTERN)).map(branchName).map((name) => ({
    name,
    path: paths[name] ?? null,
    merged: merged.has(name),
    ahead: count(root, `${base}..${name}`),
    dirty: paths[name] ? lines(git(paths[name], "status", "--porcelain")).length > 0 : false,
  }));
  return { base, unpushed: git(root, "rev-parse", "@{u}") ? count(root, "@{u}..HEAD") : 0, features };
}

const baseLine = ({ base, unpushed }) =>
  `base: ${base}${unpushed ? `, ${unpushed} commit(s) not pushed (push only if the user asks)` : ""}`;

function featureLine(feature, base, runId) {
  const mark = runId && feature.name === featureBranch(runId) ? " (this run)" : "";
  return `- ${feature.name}${mark}: ${nextStep(feature, base)}`;
}

function nextStep({ name, path, merged, ahead, dirty }, base) {
  const remove = path ? removeWorktreeCommand(worktreeSelector(path)) : `git branch -d ${name}`;
  if (dirty) return `uncommitted changes in ${path}; commit or discard them before merging`;
  if (merged) return `already in ${base}; remove with: ${remove}`;
  return `${ahead} commit(s) ahead of ${base}; from ${base}: git merge --no-ff ${name}, then ${remove}`;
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
