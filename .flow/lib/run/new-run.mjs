import { mkdirSync, readdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname } from "node:path";
import { readCurrentRun, writeCurrentRun } from "./current-run.mjs";
import { DEFAULT_KIND, KINDS } from "./kinds.mjs";
import { runDir, runTempDir } from "./paths.mjs";
import { newState, writeState } from "./state.mjs";

/** Starts a run. Only one run is active at a time. Returns the effective kind. */
export function createRun(root, id, kind = DEFAULT_KIND) {
  if (!/^[a-z0-9-]+$/.test(id)) throw new Error("run id: lowercase letters, digits and dashes only");
  if (!KINDS.includes(kind)) throw new Error(`kind must be one of: ${KINDS.join(", ")}`);
  const active = readCurrentRun(root);
  if (active) throw new Error(`run "${active.id}" is still active; close it first`);
  mkdirSync(dirname(runDir(root, id)), { recursive: true });
  mkdirSync(runDir(root, id)); // fails if the run already exists
  mkdirSync(runTempDir(id), { recursive: true });
  writeState(root, id, newState(kind, readdirSync(tmpdir())));
  writeCurrentRun(root, { id, temp: runTempDir(id) }); // last: a failure above leaves no phantom active run
  return kind;
}
