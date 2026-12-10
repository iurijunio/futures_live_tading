import { readFileSync, statSync } from "node:fs";
import { join } from "node:path";

const MAX_BYTES = 1_000_000;

/** Lines of a text file, or [] when it is gone, too big or unreadable (a check must not stop the run). */
export function readLines(root, file) {
  try {
    const path = join(root, file);
    return statSync(path).size > MAX_BYTES ? [] : readFileSync(path, "utf8").split(/\r?\n/);
  } catch {
    return []; // swallow: deleted, locked or binary files are not this check's business
  }
}
