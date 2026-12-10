// Mechanical part of the code standard. The reviewer reads only what a machine cannot judge.
import { readFileSync } from "node:fs";
import { extname, join } from "node:path";
import { runLine, tail } from "../proc.mjs";
import { changedFiles } from "./changed-files.mjs";

const CODE_EXTENSIONS = new Set([
  ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".py", ".css", ".scss", ".html", ".vue", ".svelte", ".go", ".rs", ".java",
]);

export function countLines(text) {
  return text.split("\n").length - (text.endsWith("\n") ? 1 : 0);
}

export function oversizedFiles(root, files, maxLines) {
  return files
    .filter((file) => CODE_EXTENSIONS.has(extname(file)))
    .map((file) => ({ file, lines: countLines(readFileSync(join(root, file), "utf8")) }))
    .filter(({ lines }) => lines > maxLines)
    .map(({ file, lines }) => `${file}: ${lines} lines (max ${maxLines})`);
}

export function runChecks(root, { limits, checks }) {
  const problems = oversizedFiles(root, changedFiles(root), limits.maxFileLines);
  for (const line of checks) {
    const result = runLine(line, { cwd: root });
    if (!result.ok) problems.push(`\`${line}\` failed:\n${tail(result.output, 6)}`);
  }
  return problems;
}
