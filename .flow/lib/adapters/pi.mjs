// Pi as a worker (implementer or reviewer, even both): one guard extension that applies the rules of the
// role of the terminal it runs in, settings and skills. The role text travels in the spec, so the two roles
// do not collide on Pi's single system-prompt file.
import { piUsage } from "../telemetry/pi.mjs";
import { PROVIDER_MODEL } from "./model-format.mjs";

const SYSTEM_PROMPT = "You are a flow worker. Your role and task are the first sections of the spec you are given; follow them.\n";

export const pi = {
  roles: ["implementer", "reviewer"],
  roleInSpec: true,
  generatesFiles: true,
  multiRole: true, // its files are the same for every role
  ...PROVIDER_MODEL,
  guard: "extension (applies the role's rules, redirects TEMP)",
  skillsDir: ".pi/skills",
  marker: ".pi/extensions/flow-guard.ts",
  usage: piUsage,
  probe: ({ model }, token) => ["pi", ["-p", "--no-session", "--no-tools", "--approve", "--model", model, `Reply with exactly: ${token}`]],
  render({ roleConfig, template }) {
    const [defaultProvider, ...rest] = roleConfig.model.split("/");
    return {
      files: {
        ".pi/APPEND_SYSTEM.md": SYSTEM_PROMPT,
        ".pi/extensions/flow-guard.ts": template("adapters/pi-guard.ts"),
        ".pi/settings.json": `${JSON.stringify({ defaultProvider, defaultModel: rest.join("/") }, null, 2)}\n`,
      },
      merges: {},
    };
  },
};
