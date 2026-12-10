// Reads the `worker-start --json` receipt. Keeps coordinator output to a few fields.
import { tail } from "../proc.mjs";

function parseJsonLine(output) {
  const line = output.split(/\r?\n/).find((text) => text.trimStart().startsWith("{"));
  try {
    return line ? JSON.parse(line).result ?? null : null;
  } catch {
    return null; // swallow: not JSON, the caller falls back to plain text
  }
}

export function findDispatchId(output) {
  return parseJsonLine(output)?.dispatchId ?? /dispatch_?id"?\s*[:=]\s*"?([\w-]+)/i.exec(output)?.[1] ?? null;
}

export const findTerminal = (output) => parseJsonLine(output)?.terminal ?? null;

export function summarizeReceipt(output) {
  const receipt = parseJsonLine(output);
  const warnings = output.split(/\r?\n/).filter((line) => line.startsWith("warning:"));
  if (!receipt) return tail(output);
  const head = `dispatch=${receipt.dispatchId} state=${receipt.state} agent=${receipt.agent} model=${receipt.model}`;
  return [head, ...warnings].join("\n");
}
