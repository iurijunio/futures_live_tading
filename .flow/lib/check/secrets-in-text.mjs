// Secrets written into files: known token shapes and quoted values assigned to secret-looking names.
// Matches are described, never echoed. A deliberate placeholder or sample gets the `STATIC_OK` marker.
import { isMarkedLine, isTestFile, isText } from "./file-kinds.mjs";
import { readLines } from "./read-lines.mjs";

const SHAPES = [
  [/-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----/, "a private key"],
  [/\bAKIA[0-9A-Z]{16}\b/, "an AWS access key"],
  [/\bgh[pousr]_[A-Za-z0-9]{36,}\b/, "a GitHub token"],
  [/\bxox[baprs]-[A-Za-z0-9-]{10,}/, "a Slack token"],
  [/\bAIza[0-9A-Za-z_-]{35}\b/, "a Google API key"],
  [/\bsk-[A-Za-z0-9_-]{20,}/, "an API secret key"],
  [/\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}/, "a JSON web token"],
];
const NAMED = /\b(?:password|passwd|pwd|secret|token|api[_-]?key|apikey|private[_-]?key|access[_-]?key)\w*["']?\s*[:=]\s*["']([^"'\s]{8,})["']/i;
const ACCOUNT = /\b(?:account|conta|iban|agency|agencia)\w*["']?\s*[:=]\s*["']?\d{5,}/i;
const PLACEHOLDER = /example|sample|changeme|change-me|your|placeholder|dummy|xxx|\*\*\*|<|\$\{|process\.env|os\.environ|getenv/i;

function reasonFor(line) {
  const shape = SHAPES.find(([pattern]) => pattern.test(line));
  if (shape) return `${shape[1]} written in the file; load it from the environment and revoke this one`;
  const named = NAMED.exec(line);
  if (named && !PLACEHOLDER.test(named[1]) && !PLACEHOLDER.test(line)) return "a secret value assigned in the file; load it from the environment";
  return ACCOUNT.test(line) && !PLACEHOLDER.test(line) ? "an account number written in the file; take it from configuration" : null;
}

/** `file:line - reason` for each secret-looking value in the changed text files (tests are exempt). */
export function secretProblems(root, files) {
  return files.filter((file) => isText(file) && !isTestFile(file)).flatMap((file) =>
    readLines(root, file).flatMap((line, index) => {
      const reason = isMarkedLine(line) ? null : reasonFor(line);
      return reason ? [`${file}:${index + 1} - ${reason}`] : [];
    }));
}
