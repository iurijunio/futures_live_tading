// Run folders are local work files. Only the latest one stays; older ones go when a new run begins.
import { existsSync, readdirSync, rmSync } from "node:fs";
import { dirname } from "node:path";
import { runDir, statePath } from "./paths.mjs";
import { readStandingDispatch } from "./standing-session.mjs";
import { readState } from "./state.mjs";

/** A removed run takes its dispatch ids with it, so tabs never released are named here. */
function openTabs(states, standing) {
  const ids = states.filter((state) => !state.releasedAt).flatMap((state) => state.stages.map((entry) => entry.dispatchId));
  const open = [...new Set(ids.filter((id) => id && id !== standing))];
  if (!open.length) return "";
  return ["worker tabs of removed runs may still be open; when the user says, close each with:", ...open.map((id) => `orca orchestration worker-release --dispatch ${id}`)].join("\n");
}

/** Removes the run folders older than the latest one before `currentId`. Returns "" or warning lines. */
export function pruneRuns(root, currentId) {
  const runs = [];
  const kept = [];
  for (const id of readdirSync(dirname(runDir(root, currentId))).filter((name) => name !== currentId)) {
    if (!existsSync(statePath(root, id))) continue; // not a harness run: never deleted
    try {
      const state = readState(root, id);
      runs.push({ id, state, at: state.closedAt ?? state.startedAt ?? 0 }); // runs from older versions have no dates
    } catch {
      kept.push(id); // unreadable state: left for the user to look at
    }
  }
  const old = runs.sort((a, b) => b.at - a.at).slice(1);
  for (const { id } of old) rmSync(runDir(root, id), { recursive: true, force: true });
  const unread = kept.length ? `old runs not removed (unreadable state): ${kept.join(", ")}` : "";
  return [unread, openTabs(old.map((run) => run.state), readStandingDispatch(root))].filter(Boolean).join("\n");
}
