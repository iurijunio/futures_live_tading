import { spawnSync } from "node:child_process";

const WINDOWS = process.platform === "win32";

// Windows cmd quoting: arguments with these characters cannot be passed safely.
function quote(arg) {
  if (/["%\r\n]/.test(arg)) throw new Error(`unsafe character in argument: ${arg}`);
  return /^[\w./:=@\\-]+$/.test(arg) ? arg : `"${arg}"`;
}

function toResult(result, raw) {
  const stdout = raw ? (result.stdout ?? "") : (result.stdout ?? "").trim();
  const stderr = `${result.stderr ?? ""}${result.error?.message ?? ""}`.trim();
  return { ok: result.status === 0, stdout, stderr, output: `${stdout.trim()}\n${stderr}`.trim() };
}

/** Runs a full shell line as written (for user-configured commands such as `npm test`). */
export function runLine(line, { cwd = process.cwd(), timeoutMs = 120_000, raw = false } = {}) {
  return toResult(spawnSync(line, { cwd, shell: true, encoding: "utf8", timeout: timeoutMs, input: "" }), raw);
}

/** Runs a CLI with safe arguments: through the shell on Windows (.cmd shims), directly elsewhere. */
export function run(command, args, { cwd = process.cwd(), timeoutMs = 120_000, raw = false } = {}) {
  if (WINDOWS) return runLine([command, ...args].map(quote).join(" "), { cwd, timeoutMs, raw });
  return toResult(spawnSync(command, args, { cwd, encoding: "utf8", timeout: timeoutMs, input: "" }), raw);
}

export function tail(text, lines = 8) {
  return text.split(/\r?\n/).slice(-lines).join("\n");
}
