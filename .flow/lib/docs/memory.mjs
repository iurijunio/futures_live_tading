// docs/memory.md: a capped list of decisions and lessons that every new session reads first.
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { DOCS_DIR } from "./layout.mjs";

export const MEMORY_FILE = `${DOCS_DIR}/memory.md`;
const MAX_LINES = 40;
const HEADINGS = { decision: "## Decisions", lesson: "## Lessons" };

/** Adds one line under its heading. Refuses when the file is full or the kind is unknown. */
export function remember(root, kind, text) {
  const heading = HEADINGS[kind];
  if (!heading) throw new Error(`kind must be one of: ${Object.keys(HEADINGS).join(", ")}`);
  const path = join(root, MEMORY_FILE);
  if (!existsSync(path)) throw new Error(`${MEMORY_FILE} does not exist; run docs-init`);
  const lines = readFileSync(path, "utf8").trimEnd().split(/\r?\n/);
  if (lines.length >= MAX_LINES) throw new Error(`${MEMORY_FILE} is full (${MAX_LINES} lines); prune it with the user first`);
  const entry = `- ${text.replace(/\s+/g, " ").trim()}`;
  const at = lines.indexOf(heading);
  if (at < 0) throw new Error(`${MEMORY_FILE} has no "${heading}" heading`);
  const next = lines.findIndex((line, index) => index > at && line.startsWith("## "));
  lines.splice(next < 0 ? lines.length : next, 0, entry);
  writeFileSync(path, `${lines.join("\n")}\n`);
  return entry;
}

/** The numbered lines and the space left, for curating the file. */
export function memoryStatus(root) {
  const path = join(root, MEMORY_FILE);
  if (!existsSync(path)) return `${MEMORY_FILE} does not exist; run docs-init`;
  const lines = readFileSync(path, "utf8").trimEnd().split(/\r?\n/);
  return [`${lines.length}/${MAX_LINES} lines`, ...lines.map((line, index) => `${String(index + 1).padStart(2)}| ${line}`)].join("\n");
}
