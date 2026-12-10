// A feature runs in its own Orca worktree and branch. Created once, when the run begins.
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

/** Returns { path, selector } of the new worktree. */
export function createFeatureWorktree(root, id) {
  const result = run("orca", ["worktree", "create", "--name", id, "--branch", `feature/${id}`, "--no-parent", "--json"], { cwd: root, timeoutMs: 300_000 });
  if (!result.ok) throw new Error(`worktree create failed: ${tail(result.output, 3)}`);
  const path = parseWorktreePath(result.stdout);
  if (!path) throw new Error(`worktree/branch feature/${id} may exist but its path was not readable; remove it with: orca worktree rm --worktree name:${id} --force --delete-branch`);
  return { path, selector: `path:${path}` };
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
  const result = run("orca", ["worktree", "rm", "--worktree", worktree.selector, "--force", "--delete-branch"], { cwd: root });
  return result.ok ? "" : `could not remove worktree ${worktree.path}: ${tail(result.output, 1)}`;
}

/** The harness files are untracked until committed, so a fresh worktree may lack them. */
export function missingHarness(worktreePath, config) {
  return requiredFiles(config).filter((file) => !existsSync(join(worktreePath, file)));
}

export const harnessAdvice = (missing) =>
  `the feature worktree lacks ${missing.join(", ")}; commit the harness files (git add ${[...new Set(missing.map((file) => file.split(/[\\/]/)[0]))].join(" ")}) and start again. Check with: ${FLOW_CLI} preflight`;
