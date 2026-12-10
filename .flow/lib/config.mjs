import { existsSync, readFileSync } from "node:fs";
import { ADAPTERS } from "./adapters/index.mjs";
import { validateChecks } from "./check/project-checks.mjs";
import { OPTIONAL_ROLES, ROLES, activeRoles } from "./roles/roles.mjs";

const FORMAT_VERSION = 2;
/** Workers may be any agent (unguarded roles get their text in the spec); these two need the adapter's own mechanism. */
const STRICT_ROLES = ["coordinator", "researcher"];
const DEFAULTS = { limits: { maxFileLines: 500 }, checks: [] };

function checkRole(raw, role) {
  const { agent, model } = raw.roles?.[role] ?? {};
  const adapter = ADAPTERS[agent];
  if (!adapter) throw new Error(`roles.${role}.agent must be one of: ${Object.keys(ADAPTERS).join(", ")}`);
  if (STRICT_ROLES.includes(role) && !adapter.roles.includes(role)) throw new Error(`agent "${agent}" has no adapter for the ${role} role (supports: ${adapter.roles.join(", ")})`);
  if (role !== "coordinator" && !adapter.modelPattern.test(model ?? "")) throw new Error(`roles.${role}.model must look like ${adapter.modelExample}`);
  return { agent, owned: adapter.roles.includes(role) };
}

/** What is decided inside an installed project (`checks`, `limits`), or {} when it has no config yet. */
export function readProjectSettings(path) {
  if (!existsSync(path)) return {};
  const { checks, limits } = JSON.parse(readFileSync(path, "utf8"));
  if (checks !== undefined) validateChecks(checks);
  return { checks, limits };
}

export function readConfig(path) {
  const raw = JSON.parse(readFileSync(path, "utf8"));
  if (raw.version !== FORMAT_VERSION) throw new Error(`unsupported config version: ${raw.version}`);
  const unknown = Object.keys(raw.roles ?? {}).filter((role) => ![...ROLES, ...OPTIONAL_ROLES].includes(role));
  if (unknown.length) throw new Error(`unknown role(s): ${unknown.join(", ")}; roles are ${[...ROLES, ...OPTIONAL_ROLES].join(", ")}`);
  const agents = activeRoles(raw).map((role) => checkRole(raw, role)).filter(({ agent, owned }) => owned && ADAPTERS[agent].generatesFiles && !ADAPTERS[agent].multiRole).map(({ agent }) => agent);
  if (raw.roles?.researcher && raw.roles.researcher.agent !== raw.roles.coordinator?.agent) {
    throw new Error("the researcher runs inside the coordinator's session: roles.researcher.agent must equal roles.coordinator.agent");
  }
  if (new Set(agents).size !== agents.length) throw new Error("each role needs a different agent (their generated files would collide)");
  const config = { ...DEFAULTS, ...raw, limits: { ...DEFAULTS.limits, ...raw.limits } };
  validateChecks(config.checks);
  return config;
}
