// Policy (pure): which worker session a stage talks to.
// Feature: the run's own implementer session. Bugfix: the standing implementer session.
import { STAGES } from "./stages.mjs";

const isImplementer = (stage) => STAGES[stage].role === "implementer";

/** Dispatch id to send the stage to, or null when a new worker must be started. */
export function reusableDispatch(state, stage, standingDispatch) {
  if (!isImplementer(stage)) return null;
  if (state.kind === "bugfix") return standingDispatch;
  return state.stages.find((entry) => isImplementer(entry.stage) && entry.dispatchId)?.dispatchId ?? null;
}

export const remembersStanding = (state, stage) => state.kind === "bugfix" && isImplementer(stage);

export const releasesStanding = (standingDispatch, releasedIds) =>
  standingDispatch !== null && releasedIds.includes(standingDispatch);
