// Short text for the coordinator: what to consider promoting to a rule, hook, skill, script or check.
import { CANDIDATE_AT, openItems } from "./ledger.mjs";

const LIMIT = 12;
const clip = (text) => (text.length > 150 ? `${text.slice(0, 147)}...` : text);

export function learnReport(root) {
  const items = openItems(root);
  if (!items.length) return "no open improvement notes";
  const lines = items.slice(0, LIMIT).map((item) => {
    const mark = item.count >= CANDIDATE_AT ? "CANDIDATE" : "note";
    return `${mark} ${item.agent} ${item.id} x${item.count} ${item.kind}: ${clip(item.text)}`;
  });
  const hidden = items.length - lines.length;
  if (hidden > 0) lines.push(`(+${hidden} more)`);
  lines.push("Propose the cheapest form to the user: check/hook > rule > skill > script. After approval and the change: resolve <agent> <id> promoted <form>.");
  return lines.join("\n");
}
