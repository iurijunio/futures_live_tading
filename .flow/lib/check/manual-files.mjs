// Files a person must create by hand (secrets, local config) need a ready model next to them.
// Found from code: a quoted file name that looks like local config and that git ignores.
import { existsSync } from "node:fs";
import { basename, dirname, extname, join } from "node:path";
import { run } from "../proc.mjs";
import { isCode, isCommentLine, isMarkedLine, isTestFile } from "./file-kinds.mjs";
import { readLines } from "./read-lines.mjs";

const QUOTED = /["'`]([^"'`\s${}%]+)["'`]/g;
const MODEL_WORDS = /example|sample|template|dist/i;
const LOCAL_NAME = /(local|secret|credential|token)/i;
const LOCAL_EXTENSIONS = new Set([".json", ".yml", ".yaml", ".toml", ".ini", ".env", ".cfg"]);
const KEY_EXTENSIONS = new Set([".pem", ".key"]);

function needsHand(name) {
  const base = basename(name);
  if (MODEL_WORDS.test(base)) return false;
  const ext = extname(base).toLowerCase();
  return /^\.env(\..+)?$/.test(base) || KEY_EXTENSIONS.has(ext) || (LOCAL_NAME.test(base) && LOCAL_EXTENSIONS.has(ext));
}

function isIgnored(root, name) {
  try {
    return run("git", ["check-ignore", "-q", "--", name], { cwd: root }).ok;
  } catch {
    return false; // swallow: an argument the command line cannot carry is not a known ignored file
  }
}

/** Model file names that would satisfy `name`: `<name>.example` and `<stem>.example<ext>`. */
function modelNames(name) {
  const base = basename(name);
  const ext = extname(base);
  const stem = base.slice(0, base.length - ext.length);
  const spelled = ["example", "sample", "template"];
  return [...spelled.map((word) => `${base}.${word}`), ...(ext && stem ? spelled.map((word) => `${stem}.${word}${ext}`) : [])];
}

const hasModel = (root, file, name) =>
  [dirname(name), ".", dirname(file)].some((dir) => modelNames(name).some((model) => existsSync(join(root, dir, model))));

/** `file:line - reason` for each hand-made file the changed code reads that has no model beside it. */
export function manualFileProblems(root, files) {
  return files.filter((file) => isCode(file) && !isTestFile(file)).flatMap((file) =>
    readLines(root, file).flatMap((line, index) => {
      if (isCommentLine(file, line) || isMarkedLine(line)) return [];
      return [...line.matchAll(QUOTED)].map((match) => match[1])
        .filter((name) => needsHand(name) && (/^\.env/.test(basename(name)) || isIgnored(root, name)) && !hasModel(root, file, name))
        .map((name) => `${file}:${index + 1} - ${basename(name)} is created by hand but has no model; add ${modelNames(name)[0]} with placeholder values`);
    }));
}
