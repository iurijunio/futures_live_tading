// Copies the harness into a project. Never overwrites a file the project already changed.
import { cpSync, existsSync, mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { adapterOf, roleInSpec } from "../adapters/index.mjs";
import { isUndecided } from "../check/project-checks.mjs";
import { readConfig, readProjectSettings } from "../config.mjs";
import { roleFile } from "../run/paths.mjs";
import { COORDINATOR_FILE, CONFIG_FILE, FLOW_DIR, GENERATED_IGNORES, LIB_DIR, STANDARDS_FILE, TEMPLATES_DIR } from "../run/paths.mjs";
import { upsertAgentsBlock } from "./agents-block.mjs";
import { activeRoles, neutralSkillFiles, skillFiles } from "../roles/roles.mjs";
import { renderTemplate } from "./template.mjs";

const json = (value) => `${JSON.stringify(value, null, 2)}\n`;

/** `checks` and `limits` are decided inside the project: a reinstall keeps them. */
function withProjectSettings(config, target) {
  const { checks, limits } = readProjectSettings(join(target, FLOW_DIR, CONFIG_FILE));
  const decided = checks !== undefined && !isUndecided(checks);
  return { ...config, ...(decided && { checks }), limits: { ...config.limits, ...limits } };
}

/** Every generated file, and the JSON merges, for the roles the config assigns. */
function plan(source, config) {
  const rule = (name) => readFileSync(join(source, "templates", "rules", name), "utf8").trim();
  const template = (name, variables) => renderTemplate(readFileSync(join(source, "templates", name), "utf8"), { researchRule: rule(config.roles.researcher ? "research-on.md" : "research-off.md"), ...variables });
  const files = {
    [`${FLOW_DIR}/${CONFIG_FILE}`]: json(config),
    [`${FLOW_DIR}/.gitignore`]: `${GENERATED_IGNORES.join("\n")}\n`,
    [`${FLOW_DIR}/${STANDARDS_FILE}`]: template("code-standards.md"),
    [COORDINATOR_FILE]: template("coordinator.md"),
  };
  for (const name of readdirSync(join(source, "templates", "docs"))) files[`${FLOW_DIR}/${TEMPLATES_DIR}/${name}`] = template(`docs/${name}`);
  const merges = {};
  for (const role of activeRoles(config)) {
    const adapter = adapterOf(config, role);
    const body = template(role === "coordinator" ? "coordinator.md" : `roles/${role}.md`);
    if (roleInSpec(config, role)) files[roleFile(role)] = body; // sent inside the spec: the tool has no role file of its own
    const out = adapter.render({ role, roleConfig: config.roles[role], body, template });
    Object.assign(files, out.files);
    Object.assign(merges, out.merges);
    for (const { name, path } of adapter.skillsDir ? skillFiles(role, adapter.skillsDir) : neutralSkillFiles(role)) {
      files[path] = template(`skills/${name}.md`);
    }
  }
  return { files, merges };
}

/** The first path segment of each generated file ("opencode.json" stays as is). */
const topFolders = (paths) => [...new Set(paths.map((path) => path.split("/")[0]))].sort();

function writeNew(path, content, skipped, update) {
  if (existsSync(path)) {
    if (readFileSync(path, "utf8") === content) return;
    skipped.push(path);
    if (!update) return;
  }
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, content);
}

function merge(target, file, change) {
  const path = join(target, file);
  const current = existsSync(path) ? JSON.parse(readFileSync(path, "utf8")) : {};
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, json(change(current)));
}

/** Returns the files that differed from the new templates: kept as they were, or replaced when `update` is set. */
export function install(source, target, { update = false } = {}) {
  if (!existsSync(target)) throw new Error(`target does not exist: ${target}`);
  const config = withProjectSettings(readConfig(join(source, "harness.config.json")), target);
  const skipped = [];
  rmSync(join(target, FLOW_DIR, LIB_DIR), { recursive: true, force: true }); // no stale modules
  cpSync(join(source, "src"), join(target, FLOW_DIR, LIB_DIR), { recursive: true });
  const { files, merges } = plan(source, config);
  for (const [file, content] of Object.entries(files)) writeNew(join(target, file), content, skipped, update);
  for (const [file, change] of Object.entries(merges)) merge(target, file, change);
  upsertAgentsBlock(target, topFolders(Object.keys(files)));
  return skipped;
}
