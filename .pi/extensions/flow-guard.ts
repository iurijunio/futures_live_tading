// For Orca-managed Pi sessions only: sends temp files to the run folder and blocks what the
// implementer role must never do.
import { checkWorkerCall } from "../../.flow/lib/guard/rules.mjs";
import { readCurrentRun, roleOfTerminal } from "../../.flow/lib/run/current-run.mjs";

export default function (pi) {
  pi.on("session_start", () => {
    if (!process.env.ORCA_PANE_KEY) return;
    const temp = readCurrentRun(process.cwd())?.temp;
    if (temp) Object.assign(process.env, { TEMP: temp, TMP: temp, TMPDIR: temp });
  });

  pi.on("tool_call", async (event) => {
    if (!process.env.ORCA_PANE_KEY) return;
    const input = event.input ?? {};
    const path = input.path ?? input.file_path ?? "";
    const role = roleOfTerminal(process.cwd(), process.env.ORCA_TERMINAL_HANDLE) ?? "implementer";
    const verdict = checkWorkerCall({ role, run: readCurrentRun(process.cwd()), command: input.command, path, isWrite: isWrite(event) });
    if (verdict) return { block: true, reason: verdict.reason };
  });
}

function isWrite(event) {
  return event.toolName === "write" || event.toolName === "edit";
}
