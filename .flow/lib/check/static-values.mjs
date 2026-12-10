// Values written into code that stop being right with the day, the host or the environment.
// Warnings, not failures: a real constant is marked with the `STATIC_OK` comment on its line.
import { isCode, isCommentLine, isMarkedLine, isTestFile } from "./file-kinds.mjs";
import { readLines } from "./read-lines.mjs";

const PATTERNS = [
  [/\b(?:19|20)\d{2}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])\b/, "fixed date: take it from the clock or from configuration"],
  [/\b(?:year|YEAR|Year)\b\s*[:=]\s*(?:19|20)\d{2}\b|new Date\(\s*(?:19|20)\d{2}\b/, "fixed year: take it from the clock"],
  [/\b1[5-9]\d{8}(?:\d{3})?\b/, "looks like a fixed timestamp"],
  [/\b(?:\d{1,3}\.){3}\d{1,3}\b/, "fixed IP address: take it from configuration"],
  [/\b(?:localhost|127\.0\.0\.1)\b/, "fixed host (and port): take it from configuration"],
  [/\bport\b["']?\s*[:=]\s*\d{2,5}\b/i, "fixed port: take it from configuration"],
  [/["'`](?:[A-Za-z]:[\\/]|\/(?:etc|var|opt|usr|srv|mnt|tmp)\/)/, "absolute path: use a path relative to the project or from configuration"],
];
const TRAILING_COMMENT = /\s(?:\/\/|#)\s.*$/; // needs a space before it, so "http://host" is kept

/** `file:line - reason` for each suspicious literal in changed code (tests and commented lines skipped). */
export function staticValueWarnings(root, files) {
  return files.filter((file) => isCode(file) && !isTestFile(file)).flatMap((file) =>
    readLines(root, file).flatMap((line, index) => {
      if (isCommentLine(file, line) || isMarkedLine(line)) return [];
      const code = line.replace(TRAILING_COMMENT, "");
      const hit = PATTERNS.find(([pattern]) => pattern.test(code));
      return hit ? [`${file}:${index + 1} - ${hit[1]}`] : [];
    }));
}
