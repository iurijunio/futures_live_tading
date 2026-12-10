// Mechanical part of the code standard. The reviewer reads only what a machine cannot judge.
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { runLine, tail } from "../proc.mjs";
import { isSpecFile, runDirRelative } from "../run/paths.mjs";
import { changedFiles } from "./changed-files.mjs";
import { STATIC_OK, isCode, isHarnessFile } from "./file-kinds.mjs";
import { manualFileProblems } from "./manual-files.mjs";
import { projectCommands } from "./project-checks.mjs";
import { personalDataProblems } from "./personal-data.mjs";
import { secretProblems } from "./secrets-in-text.mjs";
import { staticValueWarnings } from "./static-values.mjs";

export function countLines(text) {
  return text.split("\n").length - (text.endsWith("\n") ? 1 : 0);
}

export function oversizedFiles(root, files, maxLines) {
  return files
    .filter(isCode)
    .map((file) => ({ file, lines: countLines(readFileSync(join(root, file), "utf8")) }))
    .filter(({ lines }) => lines > maxLines)
    .map(({ file, lines }) => `${file}: ${lines} lines (max ${maxLines})`);
}

/** Blocking problems: size, personal data, secrets, hand-made files without a model, then the project's own checks. */
export function runChecks(root, { limits, checks }) {
  const files = projectFiles(root);
  const problems = [
    ...oversizedFiles(root, files, limits.maxFileLines),
    ...personalDataProblems(root, files),
    ...secretProblems(root, files),
    ...manualFileProblems(root, files),
  ];
  for (const line of projectCommands(checks)) {
    const result = runLine(line, { cwd: root });
    if (!result.ok) problems.push(`\`${line}\` failed:\n${tail(result.output, 6)}`);
  }
  return problems;
}

/** Personal data in the run's own tasks and reports (they are committed; the specs are not). */
export function runFileExposure(root, id) {
  const dir = runDirRelative(id);
  const files = readdirSync(join(root, dir)).filter((name) => name.endsWith(".md") && !isSpecFile(name)).map((name) => `${dir}/${name}`);
  return personalDataProblems(root, files);
}

/** The warnings as printed under the result of `check`: the first 20, then a count. */
export function formatWarnings(warnings) {
  if (!warnings.length) return "";
  const more = warnings.length > 20 ? `\n... and ${warnings.length - 20} more` : "";
  return `\nwarnings, not blocking (a real constant gets \`${STATIC_OK} <reason>\` on its line):\n${warnings.slice(0, 20).join("\n")}${more}`;
}

/** Things to look at that are not always wrong. Never blocks. */
export const runWarnings = (root) => staticValueWarnings(root, projectFiles(root));

const projectFiles = (root) => changedFiles(root).filter((file) => !isHarnessFile(file));
