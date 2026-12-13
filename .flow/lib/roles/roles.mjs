// The roles of the flow and the skills each one uses. One template per skill; an adapter places the
// copies where its tool looks, and the coordinator's skills are read by path.
import { NEUTRAL_SKILLS_DIR } from "../run/paths.mjs";

export const ROLES = ["coordinator", "implementer", "reviewer"];
export const OPTIONAL_ROLES = ["researcher"];

/** The required roles plus the optional ones this config uses. */
export const activeRoles = (config) => [...ROLES, ...OPTIONAL_ROLES.filter((role) => config.roles[role])];

export const ROLE_SKILLS = {
  implementer: ["ground-truth", "surgical-change", "fix-from-review", "ponytail"],
  reviewer: ["architecture-review", "browser-test"],
  researcher: ["research"],
  coordinator: ["humanize", "promote-improvement", "curate-memory"],
};

/** Where a worker finds a skill by name: the tool's own folder when it has one, else the neutral one. */
export const skillPathPattern = (skillsDir) => (skillsDir ? `${skillsDir}/<name>/SKILL.md` : `${NEUTRAL_SKILLS_DIR}/<name>.md`);

/** Skills a tool loads from its own folder. */
export const skillFiles = (role, skillsDir) =>
  (ROLE_SKILLS[role] ?? []).map((name) => ({ name, path: `${skillsDir}/${name}/SKILL.md` }));

/** Skills kept in the neutral folder, for a role whose tool has none of its own. */
export const neutralSkillFiles = (role) =>
  (ROLE_SKILLS[role] ?? []).map((name) => ({ name, path: `${NEUTRAL_SKILLS_DIR}/${name}.md` }));
