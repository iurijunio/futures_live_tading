// Token report of one run, per role, plus a hint when the coordinator costs more than the workers.
import { adapterOf } from "../adapters/index.mjs";
import { ROLES } from "../roles/roles.mjs";
import { billable, formatUsage } from "./usage.mjs";

// A reader that fails (tool changed its format, no sqlite) must not stop `close`: say so, per role.
function line(label, read) {
  try {
    const usage = read();
    return { label, usage, text: usage ? `${label}: ${formatUsage(usage)} (${usage.sessions} session(s))` : `${label}: no data found` };
  } catch (error) {
    return { label, usage: null, text: `${label}: unavailable (${error.message})` };
  }
}

/**
 * `state` is the run state; `config` the harness config. A tool's data is read per folder, so roles
 * that share an agent and a folder (same tool in a bugfix, which stays in the project root) cannot be
 * told apart: they become one row, counted once.
 */
export function tokensReport(root, state, config) {
  if (!state.startedAt) return "run has no start time (created before token tracking); nothing to report";
  const window = { since: state.startedAt, until: state.closedAt ?? Infinity };
  const folderOf = (role) => (role === "coordinator" ? root : state.worktree?.path ?? root);
  const groups = new Map();
  for (const role of ROLES) {
    const key = `${config.roles[role].agent}|${folderOf(role).toLowerCase()}`;
    groups.set(key, [...(groups.get(key) ?? []), role]);
  }
  const rows = [...groups.values()].map((roles) => {
    const [first] = roles;
    const label = `${roles.join(" + ")} (${config.roles[first].agent}${roles.length > 1 ? ", same tool and folder: counted once" : ""})`;
    return { roles, ...line(label, () => adapterOf(config, first).usage(folderOf(first), window)) };
  });
  const coordinator = rows.find((row) => row.roles[0] === "coordinator");
  const workerTotal = rows.filter((row) => row !== coordinator).reduce((sum, row) => sum + (row.usage ? billable(row.usage) : 0), 0);
  const hint = coordinator.usage && coordinator.roles.length === 1 && workerTotal > 0 && billable(coordinator.usage) > workerTotal
    ? ["HINT: the coordinator used more tokens than all workers; check long reads, repeated reports or work done by hand, then `note coordinator tokens <what>`."]
    : [];
  return [...rows.map((row) => row.text), ...hint].join("\n");
}
