// OpenCode as a worker (implementer or reviewer, one per project: its default agent is a single file).
// An agent file with permissions, default agent, skills.
import { PROVIDER_MODEL } from "./model-format.mjs";
import { editRules, secretRules, shellRules, skillRules } from "./opencode-permissions.mjs";
import { opencodeUsage } from "../telemetry/opencode.mjs";

const DESCRIPTION = {
  implementer: "Implements one task or fix. Never commits, delegates or drives the browser.",
  reviewer: "Reviews and tests one delivery. Never edits code.",
};

export const opencode = {
  roles: ["implementer", "reviewer"],
  generatesFiles: true,
  ...PROVIDER_MODEL,
  guard: "permissions (shell and edit rules, no questions)",
  skillsDir: ".opencode/skills",
  marker: (role) => `.opencode/agents/${role}.md`,
  usage: opencodeUsage,
  // `ownedRole` is the role this tool has an agent file for; without it the default agent is used.
  probe: ({ model }, token, ownedRole) => ["opencode", ["run", "--standalone", "--archived", ...(ownedRole ? ["--agent", ownedRole] : []), "--model", model, `Reply with exactly: ${token}`]],
  render({ role, roleConfig, body, template }) {
    const agent = template("adapters/opencode-agent.md", {
      description: DESCRIPTION[role], model: roleConfig.model, editRules: editRules(role), shellRules: shellRules(role),
      secretRules: secretRules(), skillRules: skillRules(role, roleConfig), roleBody: body.trim(),
    });
    const config = { $schema: "https://opencode.ai/config.json", default_agent: role, model: roleConfig.model };
    return { files: { [`.opencode/agents/${role}.md`]: agent, "opencode.json": `${JSON.stringify(config, null, 2)}\n` }, merges: {} };
  },
};
