// Claude Code as coordinator: always-on rules file and a PreToolUse hook that blocks forbidden commands.
import { FLOW_DIR, LIB_DIR } from "../run/paths.mjs";
import { claudeUsage } from "../telemetry/claude.mjs";

const HOOK_SCRIPT = "adapters/claude-hook.mjs";
export const HOOK_MATCHER = "Bash|PowerShell|Edit|Write|Read|Grep";

export function withFlowHook(settings) {
  const command = `node "$CLAUDE_PROJECT_DIR/${FLOW_DIR}/${LIB_DIR}/${HOOK_SCRIPT}"`;
  // Drop any earlier flow hook (this script or an older location) so a reinstall leaves exactly one.
  const existing = (settings.hooks?.PreToolUse ?? []).filter((item) => !JSON.stringify(item).includes("claude-hook.mjs"));
  const entry = { matcher: HOOK_MATCHER, hooks: [{ type: "command", command }] };
  return { ...settings, hooks: { ...settings.hooks, PreToolUse: [...existing, entry] } };
}

// Not the full rules: a Claude worker in this project must not load the coordinator's instructions.
const POINTER = `If you are the flow coordinator (the user opened this session to run the flow), read \`${FLOW_DIR}/coordinator.md\` before acting and follow it.
If you were started with a task spec (a worker), ignore this file.
`;

export const claude = {
  roles: ["coordinator", "researcher"],
  generatesFiles: true,
  multiRole: true, // its role files do not collide
  modelPattern: /^[a-z][a-z0-9.-]*$/,
  modelExample: "a model alias such as haiku",
  guard: "PreToolUse hook (denies worker-start and other forbidden commands, asks on risky ones)",
  baseGuard: "the PreToolUse hook still applies",
  skillsDir: null,
  marker: null,
  usage: claudeUsage,
  // Only a role with its own model (the researcher) is probed; the coordinator runs in the user's session.
  probe: ({ model }, token) => (model ? ["claude", ["-p", "--model", model, "--max-turns", "1", "--output-format", "json", `Reply with exactly: ${token}`]] : null),
  resolvedModel: (stdout) => {
    try {
      return Object.keys(JSON.parse(stdout).modelUsage ?? {})[0] ?? null;
    } catch {
      return null; // swallow: not JSON, show no version
    }
  },
  render({ role, roleConfig, body, template }) {
    if (role === "researcher") {
      const agent = template("adapters/claude-researcher.md", { researcherModel: roleConfig.model, roleBody: body.trim() });
      return { files: { ".claude/agents/researcher.md": agent }, merges: {} };
    }
    return { files: { ".claude/rules/flow.md": POINTER }, merges: { ".claude/settings.json": withFlowHook } };
  },
};
