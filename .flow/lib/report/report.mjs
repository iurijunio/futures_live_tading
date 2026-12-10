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
  const found = /^EVIDENCE:[ \t]*(\S.*)$/im.exec(text)?.[1] ?? null;
  const evidence = found?.startsWith("<") ? null : found; // the unfilled placeholder is no evidence
  return { verdict, evidence, blocking: lists.BLOCKING, minor: lists.MINOR, suggest: lists.SUGGEST };
}

export const readReport = (path) => parseReport(readFileSync(path, "utf8"));

/** Only what the coordinator must act on or relay; minor items stay in the file. */
export function summarize({ verdict, evidence, blocking, minor, suggest }, path) {
  const head = `verdict=${verdict} blocking=${blocking.length} minor=${minor.length} file=${path}`;
  const warning = verdict === "pass" && !evidence ? ["WARNING: pass without EVIDENCE; not verified"] : [];
  return [head, ...warning, ...blocking.map((item) => `- ${item}`), ...suggest.map((item) => `suggest: ${item}`)].join("\n");
}
