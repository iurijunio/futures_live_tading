// Improvement ledger: .flow/improvements/<agent>.json. The only reader and writer of the format.
// Agents note a problem or a token saving only when real; a repeat across runs makes it a candidate.
import { createHash } from "node:crypto";
import { join } from "node:path";
import { FLOW_DIR } from "../run/paths.mjs";
import { readVersioned, writeVersioned } from "../run/versioned-file.mjs";

export const AGENTS = ["coordinator", "implementer", "reviewer"];
export const KINDS = ["suggest", "error", "tokens"];
export const FORMS = ["check", "hook", "rule", "skill", "script", "none"];
export const CANDIDATE_AT = 2;

const ledgerPath = (root, agent) => join(root, FLOW_DIR, "improvements", `${agent}.json`);
const normalize = (text) => text.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim();
const itemId = (kind, text) => createHash("sha1").update(`${kind}:${normalize(text)}`).digest("hex").slice(0, 6);

function checked(agent, kind) {
  if (!AGENTS.includes(agent)) throw new Error(`agent must be one of: ${AGENTS.join(", ")}`);
  if (kind && !KINDS.includes(kind)) throw new Error(`kind must be one of: ${KINDS.join(", ")}`);
}

export function readLedger(root, agent) {
  checked(agent);
  const data = readVersioned(ledgerPath(root, agent));
  if (data && !Array.isArray(data.items)) throw new Error(`corrupted improvement ledger of ${agent}`);
  return data?.items ?? [];
}

/** Adds the note, or counts one more run for a known one. Returns "new", "repeat" or "same-run". */
export function record(root, { agent, kind, text, run }) {
  checked(agent, kind);
  const items = readLedger(root, agent);
  const id = itemId(kind, text);
  const known = items.find((item) => item.id === id);
  if (!known) {
    writeVersioned(ledgerPath(root, agent), { items: [...items, { id, kind, text, count: 1, runs: [run], status: "open" }] });
    return "new";
  }
  if (known.runs.includes(run)) return "same-run";
  const status = known.status === "promoted" ? "open" : known.status; // a promoted fix that recurs failed
  Object.assign(known, { count: known.count + 1, runs: [...known.runs, run], status });
  writeVersioned(ledgerPath(root, agent), { items });
  return "repeat";
}

export function resolveItem(root, { agent, id, status, form }) {
  checked(agent);
  if (!["promoted", "rejected"].includes(status)) throw new Error("status must be promoted or rejected");
  if (status === "promoted" && !FORMS.includes(form)) throw new Error(`form must be one of: ${FORMS.join(", ")}`);
  const items = readLedger(root, agent);
  const item = items.find((entry) => entry.id === id);
  if (!item) throw new Error(`no item ${id} for ${agent}`);
  Object.assign(item, { status, form: form ?? null });
  writeVersioned(ledgerPath(root, agent), { items });
}

/** Open items of every agent, most repeated first. */
export function openItems(root) {
  return AGENTS.flatMap((agent) => readLedger(root, agent).filter((item) => item.status === "open").map((item) => ({ agent, ...item })))
    .sort((a, b) => b.count - a.count);
}
