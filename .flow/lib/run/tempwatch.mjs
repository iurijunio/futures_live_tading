// Finds what a run left in the system temp folder. Reports; never deletes what it does not own.
import { readdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { basename } from "node:path";
import { runTempDir } from "./paths.mjs";

export function leftovers(state, id) {
  const before = new Set(state.tempBefore);
  return readdirSync(tmpdir()).filter((name) => !before.has(name) && name !== basename(runTempDir(id)));
}
