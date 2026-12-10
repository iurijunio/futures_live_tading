// One cheap real call per worker role, so a dead model or empty account is found before orchestrating.
// Also shows what hard guard each role really has.
import { activeRoles } from "../roles/roles.mjs";
import { adapterOf } from "../adapters/index.mjs";
import { run, tail } from "../proc.mjs";

const PROBE_TOKEN = "FLOW-OK";

export function preflight(root, config) {
  const orca = run("orca", ["status"], { cwd: root });
  const checks = [{ name: "orca", ok: orca.ok, detail: orca.output }];
  for (const name of activeRoles(config)) {
    const role = config.roles[name];
    const adapter = adapterOf(config, name);
    const owned = adapter.roles.includes(name);
    checks.push({ name: `${name} guard (${role.agent}): ${owned || name === "coordinator" ? adapter.guard : `no role-specific guard; ${adapter.baseGuard ?? "instructions in the spec only"}`}`, ok: true, detail: "" });
    const call = adapter.probe?.(role, PROBE_TOKEN, owned ? name : null);
    if (!call) continue;
    const result = run(call[0], call[1], { cwd: root, timeoutMs: 90_000 });
    const resolved = adapter.resolvedModel?.(result.stdout);
    checks.push({ name: `${name} (${role.agent} ${role.model}${resolved ? ` -> ${resolved}` : ""})`, ok: result.ok && result.stdout.includes(PROBE_TOKEN), detail: result.output });
  }
  return checks;
}

export function formatChecks(checks) {
  return checks
    .map(({ name, ok, detail }) => (ok ? `ok   ${name}` : `FAIL ${name}\n${tail(detail, 4)}`))
    .join("\n");
}
