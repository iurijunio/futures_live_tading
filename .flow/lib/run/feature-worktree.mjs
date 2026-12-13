// On request a feature runs in its own Orca worktree and branch, created once, when the run begins.
// Without it the run works in the project folder, on whatever branch it is on.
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
export const worktreeSelector = (path) => `path:${path}`;
export const removeWorktreeArgs = (selector, { force = false } = {}) => ["worktree", "rm", "--worktree", selector, ...(force ? ["--force"] : []), "--delete-branch"];
export const removeWorktreeCommand = (selector, options) => `orca ${removeWorktreeArgs(selector, options).join(" ")}`;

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
