// The only way work reaches a worker: one attempt, fixed model, always kept open for the user.
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { run, tail } from "../proc.mjs";
import { setWorker } from "./current-run.mjs";
import { findDispatchId, findTerminal, summarizeReceipt } from "./receipt.mjs";
import { adapterOf, roleInSpec } from "../adapters/index.mjs";
import { skillPathPattern } from "../roles/roles.mjs";
import { roleFile, specPath } from "./paths.mjs";
import { remembersStanding, reusableDispatch } from "./sessions.mjs";
import { clearStandingSession, readStandingDispatch, writeStandingDispatch } from "./standing-session.mjs";
import { columnForStage, setColumn } from "./board.mjs";
import { buildSpec } from "./spec.mjs";
import { STAGES, stageRefusal } from "./stages.mjs";
import { readState, recordStage, writeState } from "./state.mjs";

export function workerStartArgs({ agent, model }, specFile, worktree = "current") {
  return [
    "orchestration", "worker-start", "--json", "--keep-open",
    "--environment", "local", "--worktree", worktree,
    "--agent", agent, "--model", model, "--spec-file", specFile,
  ];
}

export function sendArgs(dispatchId, stage, specFile) {
  return ["orchestration", "send", "--to", `dispatch:${dispatchId}`, "--subject", stage, "--body-file", specFile];
}

function launch({ root, state, stage, role, specFile }) {
  const reuse = reusableDispatch(state, stage, readStandingDispatch(root));
  if (reuse) return { ...run("orca", sendArgs(reuse, stage, specFile), { cwd: root }), dispatchId: reuse, reused: true };
  const result = run("orca", workerStartArgs(role, specFile, state.worktree?.selector), { cwd: root, timeoutMs: 300_000 });
  return { ...result, dispatchId: findDispatchId(result.output), terminal: findTerminal(result.output) };
}

/** A tool without its own role file for this role gets the role text inside the spec. */
export function roleText(root, config, role) {
  if (!roleInSpec(config, role)) return "";
  const file = join(root, roleFile(role));
  if (!existsSync(file)) return "";
  return `${readFileSync(file, "utf8").trim()}\n\nThe skills named above are files in ${skillPathPattern(adapterOf(config, role).skillsDir)}; read one when its situation applies.`
}

export function startStage({ root, id, stage, taskFile, config, userApproved }) {
  const state = readState(root, id);
  const refusal = stageRefusal(state.stages, stage, userApproved);
  if (refusal) return { ok: false, output: refusal };

  const specFile = specPath(root, id, stage);
  writeFileSync(specFile, buildSpec(root, id, stage, readFileSync(taskFile, "utf8"), roleText(root, config, STAGES[stage].role)));
  const result = launch({ root, state, stage, role: config.roles[STAGES[stage].role], specFile });

  writeState(root, id, recordStage(state, { stage, started: result.ok, dispatchId: result.dispatchId }));
  if (result.ok && !result.dispatchId) {
    return { ok: false, output: `${tail(result.output)}\nworker started but its dispatch id was not found; ask the user.` };
  }
  if (result.ok && result.dispatchId) setWorker(state.worktree?.path ?? root, { terminal: result.terminal, dispatchId: result.dispatchId, role: STAGES[stage].role });
  if (result.ok && remembersStanding(state, stage)) writeStandingDispatch(root, result.dispatchId);
  const board = result.ok ? moveBoard(root, state, stage) : "";
  return { ok: result.ok, output: [summarizeReceipt(result.output), board, adviceFor(result, state, root)].filter(Boolean).join("\n") };
}

function adviceFor(result, state, root) {
  if (result.ok) return "End your turn; Orca wakes you.";
  if (result.reused && state.kind === "bugfix") {
    clearStandingSession(root); // its tab is gone: the next bugfix starts a fresh session
    return "The standing bugfix session did not answer and was cleared. Tell the user.";
  }
  return "Do not retry or work around. Ask the user.";
}

function moveBoard(root, state, stage) {
  const column = columnForStage(stage);
  return state.worktree && column ? setColumn(root, state.worktree.selector, column) : "";
}
