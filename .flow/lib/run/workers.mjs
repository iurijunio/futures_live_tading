// One line per worker of a run, from `orca orchestration worker-list` (text view).
import { run } from "../proc.mjs";
import { readState } from "./state.mjs";

const FIELD = (name, line) => new RegExp(`${name}=(\\S+)`).exec(line)?.[1] ?? "?";

export function summarizeWorkers(output, dispatchIds) {
  return output
    .split(/\r?\n/)
    .filter((line) => dispatchIds.some((id) => line.includes(`dispatchId=${id}`)))
    .map((line) => ["dispatchId", "agent", "state", "liveness"].map((name) => `${name}=${FIELD(name, line)}`).join(" "));
}

export function workersOfRun(root, id) {
  const ids = [...new Set(readState(root, id).stages.map((entry) => entry.dispatchId).filter(Boolean))];
  const result = run("orca", ["orchestration", "worker-list", "--limit", "100"], { cwd: root });
  const lines = summarizeWorkers(result.output, ids);
  return lines.length ? lines.join("\n") : "no workers found for this run";
}
