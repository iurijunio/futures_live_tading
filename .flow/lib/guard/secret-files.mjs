// Which files hold secrets and must not be read by an agent: `.env`, `.env.<name>`, `<name>.env` and
// `<name>.env.<ext>`, except the committed samples. One owner for the rule; guards and adapters build
// from it. The globs and the checks below say the same thing; a test compares them.
import { existsSync } from "node:fs";
import { resolve } from "node:path";

const SAMPLE_SUFFIXES = ["example", "sample", "template", "dist"];

export const SECRET_DENY_GLOBS = ["*.env", "*.env.*"];
export const SECRET_ALLOW_GLOBS = SAMPLE_SUFFIXES.map((suffix) => `*.env.${suffix}`);

const SAMPLE = new RegExp(`\\.env\\.(${SAMPLE_SUFFIXES.join("|")})$`, "i");
const NAME = /\.env(\.[^/\\]+)?$/i;
// A file name inside a command line: after a separator, up to a separator. Group 1 is the name.
// The name may carry what Windows ignores: trailing dots or spaces, a `:stream` or `::$DATA` suffix.
const BEFORE = String.raw`(?:^|[\\/\s"'=:<>(,` + "`" + `])`;
const AFTER = String.raw`(?=$|[\s"';|&)<>,` + "`" + `])`;
const IN_COMMAND = new RegExp(`${BEFORE}((?:[\\w-]+)?\\.env(?:\\.[\\w-]+)*(?::[\\w$:]*)?\\.*)${AFTER}`, "gi");
// A shell glob: a token with * ? or [ that can expand to `.env`.
const GLOB_TOKEN = new RegExp(`${BEFORE}([\\w.*?\\[\\]-]*[*?\\[][\\w.*?\\[\\]-]*)${AFTER}`, "gi");

/** Drops what Windows ignores in a file name: a `:stream` suffix and trailing dots or spaces. */
const clean = (name) => name.replace(/:.*$/, "").replace(/[. ]+$/, "");

const isSecretName = (name) => {
  const plain = clean(name);
  return NAME.test(plain) && !SAMPLE.test(plain);
};

export function isSecretPath(path) {
  return isSecretName(path.replaceAll("\\", "/").split("/").pop());
}

export const globToRegex = (glob) =>
  new RegExp(`^${glob.replace(/[.+^${}()|\\]/g, "\\$&").replace(/\*/g, ".*").replace(/\?/g, ".")}$`, "i");

// `.*` and `*` alone are too common to block; a glob needs a literal letter of "env" to count.
const globHitsEnv = (glob) => /[env]/i.test(glob.replace(/\[[^\]]*\]/g, "")) && globToRegex(glob).test(".env");

/**
 * True if a command line names a secret file. `<name>.env` without a folder is only a file when it
 * exists in `cwd` (`process.env` in a search pattern is not); `.env` and `.env.<x>` always count.
 * A backslash right after a quote (`"\.env"`) is a regex escape in a search pattern and is ignored.
 */
export function mentionsSecretFile(command, cwd = process.cwd()) {
  const named = [...command.matchAll(IN_COMMAND)].some(({ 0: whole, 1: name, index }) => {
    if (!isSecretName(name)) return false;
    const separator = whole.length > name.length ? whole[0] : "";
    if (separator === "\\" && /["']/.test(command[index - 1] ?? "")) return false;
    return name.startsWith(".") || separator === "/" || separator === "\\" || existsSync(resolve(cwd, clean(name)));
  });
  return named || [...command.matchAll(GLOB_TOKEN)].some(([, glob]) => globHitsEnv(glob));
}
