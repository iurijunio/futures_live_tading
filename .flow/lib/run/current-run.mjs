// The run in progress (one at a time). Read by the CLI and by the Pi extension.
import { currentRunPath } from "./paths.mjs";
import { readVersioned, removeFile, writeVersioned } from "./versioned-file.mjs";

export function readCurrentRun(root) {
  const data = readVersioned(currentRunPath(root));
  if (data && (typeof data.id !== "string" || typeof data.temp !== "string")) {
    throw new Error("corrupted current-run file");
  }
  return data;
}

export const writeCurrentRun = (root, run) => writeVersioned(currentRunPath(root), run);
export const clearCurrentRun = (root) => removeFile(currentRunPath(root));

/** Remembers which terminal plays which role, so a guard can tell a worker from the coordinator. */
export function setWorker(root, { terminal, dispatchId, role }) {
  const run = readCurrentRun(root);
  if (!run) return;
  const known = run.workers ?? [];
  const same = (worker) => worker.dispatchId === dispatchId || (terminal && worker.terminal === terminal);
  const previous = known.find(same);
  const entry = { terminal: terminal ?? previous?.terminal, dispatchId, role };
  writeCurrentRun(root, { ...run, workers: [...known.filter((worker) => !same(worker)), entry] });
}

/** The role of the session running in this terminal, or null when it is not a known worker. */
export const roleOfTerminal = (root, terminal) => (terminal ? readCurrentRun(root)?.workers?.find((worker) => worker.terminal === terminal)?.role ?? null : null);
