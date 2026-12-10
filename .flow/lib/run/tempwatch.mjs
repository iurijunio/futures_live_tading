// Finds what a run left in the system temp folder. Reports; never deletes what it does not own.
import { readdirSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { basename, join } from "node:path";
import { runTempDir } from "./paths.mjs";

const SLACK_MS = 2000; // clock and file system timestamp resolution

/** Entries created in the temp folder since the run began, except the run's own folder. */
export function leftovers(state, id) {
  const own = basename(runTempDir(id));
  const dir = tmpdir();
  return readdirSync(dir).filter((name) => name !== own && createdSince(join(dir, name), state.startedAt - SLACK_MS));
}

function createdSince(path, since) {
  try {
    return statSync(path).birthtimeMs >= since;
  } catch {
    return false; // vanished or locked meanwhile: not ours to report
  }
}
