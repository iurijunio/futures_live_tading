// Flow policy: implement -> review -> at most one fix. Pure, no I/O.

export const STAGES = {
  implement: { role: "implementer", after: null },
  review: { role: "reviewer", after: "implement" },
  fix: { role: "implementer", after: "review" },
};

export function stageRefusal(history, stage, userApproved = false) {
  if (!STAGES[stage]) return `unknown stage: ${stage}`;
  const previous = history.find((entry) => entry.stage === stage);
  if (previous && !userApproved) {
    return `stage "${stage}" already ${previous.started ? "ran" : "failed to start"}; stop and ask the user`;
  }
  const { after } = STAGES[stage];
  if (after && !history.some((entry) => entry.stage === after && entry.started)) {
    return `stage "${stage}" requires "${after}" first`;
  }
  return null;
}
