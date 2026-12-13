import { rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { run, tail } from "../proc.mjs";
import { clearCurrentRun, readCurrentRun } from "./current-run.mjs";
import { COLUMN, setColumn } from "./board.mjs";
import { runTempDir } from "./paths.mjs";
import { releasesStanding } from "./sessions.mjs";
import { clearStandingSession, readStandingDispatch } from "./standing-session.mjs";
import { readState, withClosed, withReleased, writeState } from "./state.mjs";
import { leftovers } from "./tempwatch.mjs";

/** Removes the run's own temp folder and lists what else appeared in the system temp folder. */
export function closeRun(root, id) {
  const state = readState(root, id);
  const strays = leftovers(state, id);
  rmSync(runTempDir(id), { recursive: true, force: true });
  writeState(root, id, withClosed(state)); // the end of the run's token window
  const lines = [`removed ${runTempDir(id)}`, "workers stay open until the user says to release them"];
  const note = clearIfActive(root, id);
  if (state.worktree) clearCurrentRun(state.worktree.path); // the marker copy begin wrote there
  lines.push(...boardLines(root, state));
  if (note) lines.push(note);
  if (strays.length) lines.push(`new in ${tmpdir()} (not deleted, ask the user):`, ...strays.map((name) => `- ${name}`));
  return lines.join("\n");
}

function clearIfActive(root, id) {
  try {
    if (readCurrentRun(root)?.id === id) clearCurrentRun(root);
    return null;
  } catch (error) {
    clearCurrentRun(root); // a corrupted marker would block every new run
    return `current-run file was corrupted and was cleared (${error.message})`;
  }
}

/** Closes the run's worker tabs. Only after the user said so. */
export function releaseRun(root, id) {
  const state = readState(root, id);
  const ids = [...new Set(state.stages.map((entry) => entry.dispatchId).filter(Boolean))];
  const released = [];
  const lines = ids.map((dispatchId) => {
    const result = run("orca", ["orchestration", "worker-release", "--dispatch", dispatchId], { cwd: root });
    if (result.ok) released.push(dispatchId);
    return result.ok ? `released ${dispatchId}` : `FAILED ${dispatchId}: ${tail(result.output, 2)}`;
  });
  if (released.length === ids.length) writeState(root, id, withReleased(state));
  if (releasesStanding(readStandingDispatch(root), released)) clearStandingSession(root);
  return lines.join("\n") || "no workers in this run";
}

// Done only when a review ran; an abandoned run keeps its column and says so.
function boardLines(root, state) {
  if (!state.worktree) return [];
  if (!state.stages.some((entry) => entry.stage === "review" && entry.started)) return ["board: no review ran, card left where it is"];
  return [setColumn(root, state.worktree.selector, COLUMN.done)].filter(Boolean);
}
