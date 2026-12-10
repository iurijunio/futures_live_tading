// Claude Code keeps one JSONL per session under projects/<project path with "-">/, and one per
// subagent below the session folder. It writes one line per content block, each repeating the usage.
import { homedir } from "node:os";
import { join } from "node:path";
import { inWindow, jsonlFiles, modifiedSince, readLines } from "./jsonl.mjs";
import { addUsage, emptyUsage } from "./usage.mjs";

export const CLAUDE_PROJECTS = join(homedir(), ".claude", "projects");
export const projectFolder = (root) => root.replace(/[^A-Za-z0-9]/g, "-");

function turnsOf(file, window, seen) {
  return readLines(file).filter((line) => {
    if (!line.message?.usage || !inWindow(line.timestamp, window)) return false;
    const key = line.message.id ? `${line.requestId ?? ""}:${line.message.id}` : null;
    if (key && seen.has(key)) return false;
    if (key) seen.add(key);
    return true;
  });
}

export function claudeUsage(root, window, projectsDir = CLAUDE_PROJECTS) {
  let total = emptyUsage();
  const seen = new Set();
  const models = new Set();
  for (const file of jsonlFiles(join(projectsDir, projectFolder(root)), { deep: true })) {
    if (!modifiedSince(file, window.since)) continue;
    const turns = turnsOf(file, window, seen);
    if (!turns.length) continue;
    for (const { message } of turns) if (message.model && !message.model.startsWith("<")) models.add(message.model);
    total = turns.reduce((sum, { message: { usage: u } }) => addUsage(sum, {
      input: u.input_tokens, output: u.output_tokens, cacheRead: u.cache_read_input_tokens, cacheWrite: u.cache_creation_input_tokens,
    }), total);
    total.sessions += 1;
  }
  return models.size ? { ...total, models: [...models].sort() } : total;
}
