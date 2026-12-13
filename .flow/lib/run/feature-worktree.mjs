// A feature runs on its own branch, in the project folder or, on request, in its own Orca worktree.
// Both are created once, when the run begins.
import { existsSync } from "node:fs";
import { join } from "node:path";
import { markerOf } from "../adapters/index.mjs";
import { ROLES } from "../roles/roles.mjs";
import { run, tail } from "../proc.mjs";
import { CONFIG_FILE, FLOW_CLI, FLOW_DIR, LIB_DIR, STANDARDS_FILE } from "./paths.mjs";

const CORE = [join(FLOW_DIR, LIB_DIR, "cli.mjs"), join(FLOW_DIR, CONFIG_FILE), join(FLOW_DIR, STANDARDS_FILE), join(FLOW_DIR, ".gitignore")];

/** Core files plus the file each worker adapter needs in the worktree. */
export const requiredFiles = (config) => [
  ...CORE, ...ROLES.map((role) => markerOf(config, role)).filter(Boolean),
];

/** Orca starts a worktree from the remote main by default, which hides commits not pushed yet; start from the local HEAD. */
export function baseArgs(root) {
  const head = run("git", ["rev-parse", "HEAD"], { cwd: root });
  return head.ok && /^[0-9a-f]{40}$/.test(head.stdout.trim()) ? ["--base-branch", head.stdout.trim()] : [];
}

/** The one place that names a feature branch and builds the commands that act on its worktree. */
export const FEATURE_BRANCH_PREFIX = "feature/";
export const featureBranch = (id) => `${FEATURE_BRANCH_PREFIX}${id}`;
export const FEATURE_BRANCH_PATTERN = `${FEATURE_BRANCH_PREFIX}*`;
const laterRunOf = (id) => id.replace(/-r\d+$/, "");

/** A later run of the same feature is named `<feature>-r<N>` and stays on the feature's branch. */
export function continuesFeature(branch, id) {
  if (!branch.startsWith(FEATURE_BRANCH_PREFIX)) return false;
  return branch === featureBranch(id) || branch === featureBranch(laterRunOf(id));
}

export const worktreeSelector = (path) => `path:${path}`;
export const removeWorktreeArgs = (selector, { force = false } = {}) => ["worktree", "rm", "--worktree", selector, ...(force ? ["--force"] : []), "--delete-branch"];
export const removeWorktreeCommand = (selector, options) => `orca ${removeWorktreeArgs(selector, options).join(" ")}`;

/** Stays on the feature's branch or switches the project folder to a new one. Returns { branch, from }. */
export function startFeatureBranch(root, id) {
  const current = run("git", ["branch", "--show-current"], { cwd: root }).stdout?.trim() ?? "";
  if (continuesFeature(current, id)) return { branch: current, from: current };
  const own = featureBranch(laterRunOf(id));
  const exists = run("git", ["rev-parse", "--verify", "--quiet", `refs/heads/${own}`], { cwd: root }).ok;
  const branch = exists ? own : featureBranch(id);
  if (current.startsWith(FEATURE_BRANCH_PREFIX)) throw new Error(`the project folder is on ${current}; switch to the base branch first, so ${branch} does not start on top of it`);
  const result = run("git", exists ? ["switch", branch] : ["switch", "-c", branch], { cwd: root });
  if (!result.ok) throw new Error(`could not create ${branch}: ${tail(result.output, 2)}`);
  return { branch, from: current || "a detached HEAD" };
}

/** Returns { path, selector } of the new worktree. */
export function createFeatureWorktree(root, id) {
  const result = run("orca", ["worktree", "create", "--name", id, "--branch", featureBranch(id), "--no-parent", ...baseArgs(root), "--json"], { cwd: root, timeoutMs: 300_000 });
  if (!result.ok) throw new Error(`worktree create failed: ${tail(result.output, 3)}`);
  const path = parseWorktreePath(result.stdout);
  if (!path) throw new Error(`worktree/branch ${featureBranch(id)} may exist but its path was not readable; remove it with: ${removeWorktreeCommand(`name:${id}`, { force: true })}`);
  return { path, selector: worktreeSelector(path) };
}

/** Path of the worktree in the `worktree create --json` output, or null. */
export function parseWorktreePath(stdout) {
  try {
    return JSON.parse(stdout).result?.worktree?.path ?? null;
  } catch {
    return null; // swallow: unreadable output, the caller reports it
  }
}

/** Removes a worktree this harness just created and that holds no work. */
export function removeFeatureWorktree(root, worktree) {
  const result = run("orca", removeWorktreeArgs(worktree.selector, { force: true }), { cwd: root });
  return result.ok ? "" : `could not remove worktree ${worktree.path}: ${tail(result.output, 1)}`;
}

/** The harness files are untracked until committed, so a fresh worktree may lack them. */
export function missingHarness(worktreePath, config) {
  return requiredFiles(config).filter((file) => !existsSync(join(worktreePath, file)));
}

export const harnessAdvice = (missing) =>
  `the feature worktree lacks ${missing.join(", ")}; commit the harness files (git add ${[...new Set(missing.map((file) => file.split(/[\\/]/)[0]))].join(" ")}) and start again. Check with: ${FLOW_CLI} preflight`;
