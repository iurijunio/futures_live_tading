// Reads the JSONL session files that Pi and Claude Code keep (they may be mid-write).
import { existsSync, readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";

/** Files of a folder and, one level down, of its subfolders (Claude keeps subagent sessions there). */
export function jsonlFiles(dir, { deep = false } = {}) {
  if (!existsSync(dir)) return [];
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) return deep ? jsonlFiles(path, { deep }) : [];
    return entry.name.endsWith(".jsonl") ? [path] : [];
  });
}

export const modifiedSince = (file, sinceMs) => statSync(file).mtimeMs >= sinceMs;

export function readLines(file) {
  return readFileSync(file, "utf8").split(/\r?\n/).filter(Boolean).flatMap((line) => {
    try {
      return [JSON.parse(line)];
    } catch {
      return []; // swallow: a line cut in half by a session that is still writing
    }
  });
}

export const inWindow = (timestamp, { since, until }) => {
  const time = Date.parse(timestamp);
  return time >= since && time <= until;
};
