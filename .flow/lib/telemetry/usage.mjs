// Token usage of one agent in one run: the common shape of every tool's own data.
export const emptyUsage = () => ({ input: 0, output: 0, cacheRead: 0, cacheWrite: 0, cost: 0, sessions: 0 });

export function addUsage(total, part) {
  return Object.fromEntries(Object.keys(total).map((key) => [key, total[key] + (part[key] ?? 0)]));
}

export const samePath = (a, b) => norm(a) === norm(b);
const norm = (path) => path.replace(/\\/g, "/").replace(/\/$/, "").toLowerCase();

const fmt = (n) => (n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n));
export const formatUsage = (u) =>
  `in ${fmt(u.input)} out ${fmt(u.output)} cache-read ${fmt(u.cacheRead)} cache-write ${fmt(u.cacheWrite)}${u.cost ? ` cost $${u.cost.toFixed(4)}` : ""}${u.models ? ` [${u.models.join(", ")}]` : ""}`;

export const billable = (u) => u.input + u.output + u.cacheWrite;
