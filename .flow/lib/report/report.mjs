// Report contract between workers and coordinator. The only reader and owner of the format.
import { readFileSync } from "node:fs";

const SECTIONS = ["BLOCKING", "MINOR", "SUGGEST"];

export const REPORT_SHAPE = `VERDICT: pass|fail
EVIDENCE: <the command you ran and the end of its output; required for pass>
BLOCKING:
- <file:line - problem, or none>
MINOR:
- <item, or none>
SUGGEST:
- <only if you saw a real problem, or a way to save tokens: the automation, rule or script to add; else none>`;

/** The first line of real content after `EVIDENCE:`, on the same line or below it, or null. */
function evidenceOf(text) {
  const after = /^EVIDENCE:(.*(?:\r?\n[\s\S]*)?)$/im.exec(text)?.[1];
  if (after === undefined) return null;
  for (const line of after.split(/\r?\n/).map((entry) => entry.trim())) {
    if (SECTIONS.includes(line.toUpperCase().replace(/:$/, "")) && line.endsWith(":")) return null;
    if (line.startsWith("<")) return null; // the unfilled placeholder is no evidence
    if (line && !line.startsWith("```") && !/^-?\s*none\.?$/i.test(line)) return line;
  }
  return null;
}

export function parseReport(text) {
  const verdict = /^VERDICT:\s*(pass|fail)\s*$/im.exec(text)?.[1].toLowerCase();
  if (!verdict) throw new Error("report has no `VERDICT: pass|fail` line");
  const lists = Object.fromEntries(SECTIONS.map((name) => [name, []]));
  let current = null;
  for (const line of text.split(/\r?\n/)) {
    const header = SECTIONS.find((name) => line.trim().toUpperCase() === `${name}:`);
    if (header) current = header;
    else if (current && line.startsWith("- ") && !/^-\s*"?none\.?"?\s*$/i.test(line)) lists[current].push(line.slice(2));
  }
  const evidence = evidenceOf(text);
  return { verdict, evidence, blocking: lists.BLOCKING, minor: lists.MINOR, suggest: lists.SUGGEST };
}

export const readReport = (path) => parseReport(readFileSync(path, "utf8"));

/** Only what the coordinator must act on or relay; minor items stay in the file. */
export function summarize({ verdict, evidence, blocking, minor, suggest }, path) {
  const head = `verdict=${verdict} blocking=${blocking.length} minor=${minor.length} file=${path}`;
  const warning = verdict === "pass" && !evidence ? ["WARNING: pass without EVIDENCE; not verified"] : [];
  return [head, ...warning, ...blocking.map((item) => `- ${item}`), ...suggest.map((item) => `suggest: ${item}`)].join("\n");
}
