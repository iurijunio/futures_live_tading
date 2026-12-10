// Turns the SUGGEST lines of a worker report into ledger notes, so agents spend no extra tokens.
import { STAGES } from "../run/stages.mjs";
import { record } from "./ledger.mjs";

/** Returns how many suggestions were new or repeated in this run. */
export function harvestSuggestions(root, { run, stage, report }) {
  const agent = STAGES[stage]?.role;
  if (!agent) return 0;
  const outcomes = report.suggest.map((text) => record(root, { agent, kind: "suggest", text, run }));
  return outcomes.filter((outcome) => outcome !== "same-run").length;
}
