// Reads and writes the small JSON contracts of .flow with a format version.
import { mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";

const FORMAT_VERSION = 1;

/** Returns the stored object, or null when the file does not exist. */
export function readVersioned(path) {
  let text;
  try {
    text = readFileSync(path, "utf8");
  } catch (error) {
    if (error.code === "ENOENT") return null; // swallow: absent file means "nothing stored"
    throw error;
  }
  const data = JSON.parse(text);
  if (data.version !== FORMAT_VERSION) throw new Error(`unsupported format version in ${path}: ${data.version}`);
  return data;
}

export function writeVersioned(path, data) {
  mkdirSync(dirname(path), { recursive: true });
  writeFileSync(path, `${JSON.stringify({ ...data, version: FORMAT_VERSION }, null, 2)}\n`);
}

export const removeFile = (path) => rmSync(path, { force: true });
