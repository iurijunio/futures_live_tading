// State of one delivery (state.json). The only reader, writer and builder of the format.
import { KINDS } from "./kinds.mjs";
import { statePath } from "./paths.mjs";
import { readVersioned, writeVersioned } from "./versioned-file.mjs";

export function readState(root, id) {
  const state = readVersioned(statePath(root, id));
  if (!state) throw new Error(`unknown run: ${id}`);
  if (!KINDS.includes(state.kind) || !Array.isArray(state.stages)) {
    throw new Error(`corrupted state for run ${id}`);
  }
  const { worktree } = state;
  if (worktree && (typeof worktree.path !== "string" || typeof worktree.selector !== "string")) {
    throw new Error(`corrupted worktree in state of run ${id}`);
  }
  if (state.branch !== undefined && typeof state.branch !== "string") throw new Error(`corrupted branch in state of run ${id}`);
  return state;
}

export const writeState = (root, id, state) => writeVersioned(statePath(root, id), state);

export const newState = (kind) => ({ kind, stages: [], startedAt: Date.now() });

export function recordStage(state, { stage, started, dispatchId }) {
  return { ...state, stages: [...state.stages, { stage, started, dispatchId }] };
}

export const withWorktree = (state, { path, selector }) => ({ ...state, worktree: { path, selector } });

/** The branch the project folder was on when a run without worktree began. */
export const withBranch = (state, branch) => ({ ...state, branch });

/** Every worker tab of the run was released. */
export const withReleased = (state) => ({ ...state, releasedAt: Date.now() });

export const withClosed = (state) => (state.closedAt ? state : { ...state, closedAt: Date.now() });
