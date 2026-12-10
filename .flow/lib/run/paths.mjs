// Single source of every path and name of the .flow layout.
import { tmpdir } from "node:os";
import { join } from "node:path";

export const FLOW_DIR = ".flow";
export const LIB_DIR = "lib";
export const RUNS_DIR = "runs";
export const CONFIG_FILE = "config.json";
export const STANDARDS_FILE = "code-standards.md";
export const COORDINATOR_FILE = `${FLOW_DIR}/coordinator.md`;
export const ROLES_DIR = `${FLOW_DIR}/roles`;
export const roleFile = (role) => `${ROLES_DIR}/${role}.md`;
export const NEUTRAL_SKILLS_DIR = `${FLOW_DIR}/skills`;
export const FLOW_CLI = `node ${FLOW_DIR}/${LIB_DIR}/cli.mjs`;

const STATE_FILE = "state.json";
const SPEC_SUFFIX = "-spec.md";
const CURRENT_RUN_FILE = "current-run.json";
const STANDING_FILE = "bugfix-session.json";
export const GENERATED_IGNORES = [`${RUNS_DIR}/*/${STATE_FILE}`, `${RUNS_DIR}/*/*${SPEC_SUFFIX}`, CURRENT_RUN_FILE, STANDING_FILE, "handoff.md"];

const flowPath = (root, ...parts) => join(root, FLOW_DIR, ...parts);
export const TEMPLATES_DIR = "templates";
export const templatePath = (root, name) => flowPath(root, TEMPLATES_DIR, name);
export const runDir = (root, id) => flowPath(root, RUNS_DIR, id);
export const statePath = (root, id) => join(runDir(root, id), STATE_FILE);
export const specPath = (root, id, stage) => join(runDir(root, id), `${stage}${SPEC_SUFFIX}`);
export const reportPath = (root, id, stage) => join(runDir(root, id), `${stage}-report.md`);
export const runTempDir = (id) => join(tmpdir(), `flow-${id}`);
export const RUN_TEMP_LABEL = "<temp>/flow-<run>"; // how reports name the temp folder without the owner's path
export const isSpecFile = (name) => name.endsWith(SPEC_SUFFIX);
/** Run folder relative to the project root, with forward slashes (for file lists and reports). */
export const runDirRelative = (id) => `${FLOW_DIR}/${RUNS_DIR}/${id}`;
export const currentRunPath = (root) => flowPath(root, CURRENT_RUN_FILE);
export const standingSessionPath = (root) => flowPath(root, STANDING_FILE);
