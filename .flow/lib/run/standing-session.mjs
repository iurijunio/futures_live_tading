// The implementer session shared by all bugfix runs.
import { standingSessionPath } from "./paths.mjs";
import { readVersioned, removeFile, writeVersioned } from "./versioned-file.mjs";

export function readStandingDispatch(root) {
  const data = readVersioned(standingSessionPath(root));
  if (!data) return null;
  if (typeof data.dispatchId !== "string") throw new Error("corrupted standing session file");
  return data.dispatchId;
}

export const writeStandingDispatch = (root, dispatchId) => writeVersioned(standingSessionPath(root), { dispatchId });
export const clearStandingSession = (root) => removeFile(standingSessionPath(root));
