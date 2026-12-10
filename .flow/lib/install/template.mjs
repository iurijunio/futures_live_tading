// Fills {{name}} variables in a template. An unknown variable is an error, never an empty string.
import { REPORT_SHAPE } from "../report/report.mjs";
import { FLOW_CLI, NEUTRAL_SKILLS_DIR } from "../run/paths.mjs";

export function renderTemplate(template, variables = {}) {
  const all = { flowCli: FLOW_CLI, reportShape: REPORT_SHAPE, neutralSkillsDir: NEUTRAL_SKILLS_DIR, ...variables };
  return template.replace(/\{\{(\w+)\}\}/g, (_, name) => {
    if (!(name in all)) throw new Error(`unknown template variable: ${name}`);
    return all[name];
  });
}
