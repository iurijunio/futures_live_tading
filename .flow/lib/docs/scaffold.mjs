// Spec-driven layout: docs/prd.md, docs/constitution.md, docs/features/<NNN-slug>/{spec,plan}.md + tasks/.
import { existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { basename, dirname, join } from "node:path";
import { templatePath } from "../run/paths.mjs";
import { DOCS_DIR, FEATURES_DIR, TASKS_DIR } from "./layout.mjs";

const SLUG = /^[a-z0-9]+(-[a-z0-9]+)*$/;
const FEATURE_ID = /^\d{3}-[a-z0-9]+(-[a-z0-9]+)*$/;

function writeFromTemplate(root, target, templateName) {
  if (existsSync(target)) return false;
  mkdirSync(dirname(target), { recursive: true });
  writeFileSync(target, readFileSync(templatePath(root, templateName), "utf8"));
  return true;
}

const checkSlug = (slug) => {
  if (!SLUG.test(slug)) throw new Error(`invalid name "${slug}": use lowercase words joined by "-"`);
};

const sorted = (dir) => (existsSync(dir) ? readdirSync(dir).sort() : []);
const nextNumber = (names) => String(names.reduce((max, name) => Math.max(max, parseInt(name, 10) || 0), 0) + 1).padStart(3, "0");

export function initDocs(root) {
  const created = [];
  for (const [file, template] of ["prd.md", "constitution.md", "memory.md"].map((name) => [name, name])) {
    if (writeFromTemplate(root, join(root, DOCS_DIR, file), template)) created.push(`${DOCS_DIR}/${file}`);
  }
  return created;
}

export function newFeature(root, slug) {
  checkSlug(slug);
  const features = join(root, FEATURES_DIR);
  if (sorted(features).some((name) => name.replace(/^\d+-/, "") === slug)) throw new Error(`feature exists: ${slug}`);
  const id = `${nextNumber(sorted(features))}-${slug}`;
  const dir = join(features, id);
  writeFromTemplate(root, join(dir, "spec.md"), "spec.md");
  writeFromTemplate(root, join(dir, "plan.md"), "plan.md");
  mkdirSync(join(dir, TASKS_DIR), { recursive: true });
  return `${FEATURES_DIR}/${id}`;
}

export function newTask(root, feature, slug) {
  checkSlug(slug);
  if (!FEATURE_ID.test(feature)) throw new Error(`invalid feature id "${feature}": expected NNN-slug`);
  const tasks = join(root, FEATURES_DIR, feature, TASKS_DIR);
  if (!existsSync(join(root, FEATURES_DIR, feature))) throw new Error(`unknown feature: ${feature}`);
  const file = join(tasks, `${nextNumber(sorted(tasks))}-${slug}.md`);
  writeFromTemplate(root, file, "task.md");
  return `${FEATURES_DIR}/${feature}/${TASKS_DIR}/${basename(file)}`;
}

export function listFeatures(root) {
  const features = join(root, FEATURES_DIR);
  const lines = sorted(features).map((id) => {
    const tasks = sorted(join(features, id, TASKS_DIR)).length;
    const has = (name) => (existsSync(join(features, id, name)) ? "yes" : "no");
    return `${id}: spec ${has("spec.md")}, plan ${has("plan.md")}, ${tasks} task(s)`;
  });
  return lines.length ? lines.join("\n") : "no features";
}
