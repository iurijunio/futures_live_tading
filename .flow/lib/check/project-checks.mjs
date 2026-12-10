// The `checks` field of the config: the commands that build and test the project.
// A list of command lines, or "none: <reason>" when the user decided the project needs none.
// An empty list means nobody decided yet, and `check` and `close` keep saying so.
const NONE = /^none:\s*\S/;

export function validateChecks(checks) {
  const isList = Array.isArray(checks) && checks.every((line) => typeof line === "string" && line.trim());
  if (isList || (typeof checks === "string" && NONE.test(checks))) return checks;
  throw new Error('checks must be a list of commands, or "none: <reason>"');
}

export const projectCommands = (checks) => (Array.isArray(checks) ? checks : []);

export const isUndecided = (checks) => Array.isArray(checks) && checks.length === 0;

export const missingChecksNotice = (checks) =>
  isUndecided(checks)
    ? 'warning: no project checks, nothing here builds or tests the project. Set "checks" in .flow/config.json to its commands, or to "none: <reason>".'
    : "";
