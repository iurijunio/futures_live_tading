// The permission lines of an OpenCode agent file, per role. Last match wins, so each list goes from
// general to specific. A permission is allow or deny, never ask: nobody is there to answer.
import { BROWSER_COMMANDS } from "../guard/browser-commands.mjs";
import { SECRET_ALLOW_GLOBS, SECRET_DENY_GLOBS } from "../guard/secret-files.mjs";
import { ROLE_SKILLS } from "../roles/roles.mjs";
import { FLOW_CLI } from "../run/paths.mjs";
import { AGENT_IDENTITY } from "./identity.mjs";

// `git diff --no-index` and `git show <rev>:<secret>` can print a secret file.
const SECRET_READING = ["git diff --no-index*", ...SECRET_DENY_GLOBS.map((glob) => `git show *:${glob}`)];

const REVIEWER_ALLOWED = [
  "orca orchestration *", "orca skills *", ...BROWSER_COMMANDS.map((command) => `orca ${command} *`),
  "git status*", "git diff*", "git log*", "git show*", "npm test*", "npm run test*", "node --test*",
  `${FLOW_CLI} check*`,
];

// The implementer may run anything except what changes history, delegates, drives the browser or starts
// another agent. Glob patterns, not regexes: `a;git commit` (no space) is still not caught here.
const IMPLEMENTER_DENIED = [
  "git commit*", "git push*", "git reset*", "git clean*", "git checkout*", "git restore*", "git rebase*",
  "orca orchestration worker-start*", "orca orchestration dispatch*", "orca task-create*", "orca terminal create*",
  "orca browser*", ...BROWSER_COMMANDS.map((command) => `orca ${command} *`),
  ...Object.values(AGENT_IDENTITY).map(({ command }) => `${command} *`),
];

// A deny also matches after a chaining separator (space, `;`, `&`, `|`, `(`) or any wrapper prefix a plugin
// may add before the permission is checked (a command wrapper did, live); an allow matches only the plain form.
const anywhere = (commands) => commands.flatMap((command) => [command, ...[" ", ";", "&", "|", "("].map((separator) => `*${separator}${command}`)]);
const lines = (action, rules) => rules.map(([resource, effect]) => `  - { action: ${action}, resource: "${resource}", effect: ${effect} }`).join("\n");

export function shellRules(role) {
  if (role === "implementer") {
    return lines("shell", [["*", "allow"], ...anywhere([...IMPLEMENTER_DENIED, ...SECRET_READING]).map((c) => [c, "deny"])]);
  }
  return lines("shell", [["*", "deny"], ...REVIEWER_ALLOWED.map((c) => [c, "allow"]), ...anywhere(SECRET_READING).map((c) => [c, "deny"])]);
}

export const editRules = (role) => (role === "implementer"
  ? lines("edit", [["*", "allow"]])
  : lines("edit", [["*", "deny"], [".flow/runs/*", "allow"]]));

export const secretRules = () => lines("read", [...SECRET_DENY_GLOBS.map((g) => [g, "deny"]), ...SECRET_ALLOW_GLOBS.map((g) => [g, "allow"])]);

export function skillRules(role, roleConfig) {
  const allowed = [...ROLE_SKILLS[role], ...(roleConfig.globalSkills ?? [])];
  return lines("skill", [["*", "deny"], ...allowed.map((name) => [name, "allow"])]);
}
