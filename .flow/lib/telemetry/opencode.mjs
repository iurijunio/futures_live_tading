// OpenCode keeps totals per session in its SQLite database (read only).
import { existsSync, readdirSync } from "node:fs";
import { createRequire } from "node:module";
import { homedir } from "node:os";
import { join } from "node:path";
import { addUsage, emptyUsage, samePath } from "./usage.mjs";

const DEFAULT_DB = join(homedir(), ".local", "share", "opencode", "opencode.db");
const ORCA_ACCOUNTS = process.env.APPDATA ? join(process.env.APPDATA, "orca", "managed-data-accounts", "opencode") : null;

/** Orca gives its OpenCode workers a data folder of their own; workers' sessions live there. */
export function opencodeDatabases(accountsDir = ORCA_ACCOUNTS, defaultDb = DEFAULT_DB) {
  const managed = accountsDir && existsSync(accountsDir)
    ? readdirSync(accountsDir).map((id) => join(accountsDir, id, "data", "opencode", "opencode.db")) : [];
  return [defaultDb, ...managed].filter((path) => existsSync(path));
}

function openReadOnly(path) {
  const emit = process.emitWarning;
  process.emitWarning = () => {}; // node:sqlite prints an experimental notice that would reach the coordinator
  try {
    return new (createRequire(import.meta.url)("node:sqlite").DatabaseSync)(path, { readOnly: true });
  } finally {
    process.emitWarning = emit;
  }
}

// Current OpenCode writes session_v2; older sessions stay in session.
const SESSION_TABLES = ["session_v2", "session"];
const hasTable = (db, name) => db.prepare("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?").get(name) !== undefined;

export function opencodeUsage(cwd, window, databases = opencodeDatabases()) {
  if (!databases.length) return null;
  return databases.map((path) => usageIn(path, cwd, window)).reduce(
    (sum, part) => ({ ...addUsage(sum, part), sessions: sum.sessions + part.sessions }), emptyUsage());
}

function usageIn(dbPath, cwd, { since, until }) {
  const db = openReadOnly(dbPath);
  try {
    const rows = SESSION_TABLES.filter((table) => hasTable(db, table)).flatMap((table) =>
      db.prepare(`SELECT directory, tokens_input, tokens_output, tokens_cache_read, tokens_cache_write, cost FROM ${table} WHERE time_created >= ? AND time_created <= ?`).all(since, until));
    return rows.filter((row) => samePath(row.directory, cwd)).reduce((sum, row) => ({
      ...addUsage(sum, { input: row.tokens_input, output: row.tokens_output, cacheRead: row.tokens_cache_read, cacheWrite: row.tokens_cache_write, cost: row.cost }),
      sessions: sum.sessions + 1,
    }), emptyUsage());
  } finally {
    db.close();
  }
}
