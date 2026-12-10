// Finds what ties a file to one person or machine: absolute home paths, the system user name, the host
// name, the git e-mail. Matches are described, never echoed: reports are committed.
import { hostname, userInfo } from "node:os";
import { run } from "../proc.mjs";
import { isMarkedLine, isTestFile, isText } from "./file-kinds.mjs";
import { readLines } from "./read-lines.mjs";

// A drive path, or a Unix-style one that starts a path (not a route like /api/Users/list), then the name before a separator.
const HOME_PATH = /(?:[A-Za-z]:[\\/]+Users[\\/]+|(?<![\w/.-])(?:\/(?:mnt\/)?[a-z]\/Users\/|\/Users\/|\/home\/))([^\\/\s"'`<>:*[(|]+)(?=[\\/])/gi;
const PLACEHOLDER = /^(user|username|you|your-?name|name|me|public|default|runner|vsts|ubuntu|\$.*|%.*|\{.*|~.*)$/i;
const GENERIC = new Set(["root", "admin", "user", "test", "dev", "pc", "host", "localhost"]);

/** Who this machine is. Read where the check runs, never stored in the repository. */
export function machineIdentity(root) {
  const email = run("git", ["config", "user.email"], { cwd: root });
  return { user: safely(() => userInfo().username), host: safely(hostname), email: email.ok ? email.stdout : "" };
}

const safely = (read) => {
  try {
    return read();
  } catch {
    return ""; // swallow: no name to look for is better than a failed check
  }
};

const literal = (text) => new RegExp(`(?<![A-Za-z0-9])${text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(?![A-Za-z0-9])`, "i");

function identityPatterns({ user, host, email }) {
  const named = [[user, "the system user name"], [host, "this machine's host name"], [email, "the git e-mail"]];
  return named
    .filter(([value]) => value && value.length >= 3 && !GENERIC.has(value.toLowerCase()))
    .map(([value, reason]) => [literal(value), reason]);
}

function problemsInLine(line, patterns) {
  const found = [];
  for (const [, name] of line.matchAll(HOME_PATH)) if (!PLACEHOLDER.test(name)) found.push("absolute path into a user's home folder; use a relative path or a variable");
  for (const [pattern, reason] of patterns) if (pattern.test(line)) found.push(reason);
  return [...new Set(found)];
}

/** `file:line - reason` for each personal detail in the changed text files (tests are exempt). */
export function personalDataProblems(root, files, identity = machineIdentity(root)) {
  const patterns = identityPatterns(identity);
  return files.filter((file) => isText(file) && !isTestFile(file)).flatMap((file) =>
    readLines(root, file).flatMap((line, index) => (isMarkedLine(line) ? [] : problemsInLine(line, patterns)).map((reason) => `${file}:${index + 1} - ${reason}`)));
}
