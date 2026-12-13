import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";
import { initDocs, listFeatures, newFeature, newTask } from "./docs/scaffold.mjs";
import { harvestSuggestions } from "./learn/harvest.mjs";
import { learnReport } from "./learn/learn.mjs";
import { record, resolveItem } from "./learn/ledger.mjs";
import { tokensReport } from "./telemetry/report.mjs";
import { readState } from "./run/state.mjs";
import { formatWarnings, runChecks, runFileExposure, runWarnings } from "./check/check.mjs";
import { missingChecksNotice } from "./check/project-checks.mjs";
import { readConfig } from "./config.mjs";
import { formatChecks, preflight } from "./preflight/preflight.mjs";
import { readReport, summarize } from "./report/report.mjs";
import { branchesReport } from "./run/branches.mjs";
import { closeRun, releaseRun } from "./run/close.mjs";
import { readCurrentRun } from "./run/current-run.mjs";
import { memoryStatus, remember } from "./docs/memory.mjs";
import { writeHandoff } from "./run/handoff.mjs";
import { beginRun } from "./run/begin.mjs";
import { CONFIG_FILE, COORDINATOR_FILE, reportPath } from "./run/paths.mjs";
import { startStage } from "./run/start.mjs";
import { workersOfRun } from "./run/workers.mjs";

const flowDir = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const root = dirname(flowDir);
const config = () => readConfig(join(flowDir, CONFIG_FILE));
const fail = (output) => {
  process.exitCode = 1;
  return output;
};

// name -> [required argument count, handler(args, flags)]
const report = ([id, stage]) => {
  const path = reportPath(root, id, stage);
  const parsed = readReport(path);
  return `${summarize(parsed, path)}${harvestNote(id, stage, parsed)}`;
};

const currentRunId = () => readCurrentRun(root)?.id;

// The verdict must always reach the coordinator: a ledger problem is shown, not thrown.
function harvestNote(run, stage, parsed) {
  try {
    const noted = harvestSuggestions(root, { run, stage, report: parsed });
    return noted ? `\n(${noted} improvement note(s) recorded)` : "";
  } catch (error) {
    return `\n(improvement ledger not updated: ${error.message})`;
  }
}

const COMMANDS = {
  preflight: [0, () => {
    const checks = preflight(root, config());
    const text = formatChecks(checks);
    return checks.some((check) => !check.ok) ? fail(text) : text;
  }],
  new: [1, ([id, kind], flags) => beginRun(root, id, kind, config(), { worktree: flags.worktree })],
  start: [3, ([id, stage, taskFile], flags) => {
    const result = startStage({ root, id, stage, taskFile, config: config(), userApproved: flags["user-approved"] });
    return result.ok ? result.output : fail(result.output);
  }],
  "docs-init": [0, () => initDocs(root).join("\n") || "docs already exist"],
  feature: [1, ([slug]) => `created ${newFeature(root, slug)}`],
  task: [2, ([feature, slug]) => `created ${newTask(root, feature, slug)}`],
  features: [0, () => listFeatures(root)],
  report: [2, report],
  note: [3, ([agent, kind, ...words]) => `note ${record(root, { agent, kind, text: words.join(" "), run: currentRunId() ?? "none" })}`],
  tokens: [1, ([id]) => tokensReport(root, readState(root, id), config())],
  learn: [0, () => learnReport(root)],
  resolve: [3, ([agent, id, status, form]) => {
    resolveItem(root, { agent, id, status, form });
    return `${id} ${status}`;
  }],
  check: [0, () => {
    const settings = config();
    const problems = runChecks(root, settings);
    const notice = missingChecksNotice(settings.checks);
    const shown = `${formatWarnings(runWarnings(root))}${notice && `\n${notice}`}`;
    return problems.length ? fail(problems.join("\n") + shown) : `check ok${shown}`;
  }],
  workers: [1, ([id]) => workersOfRun(root, id)],
  close: [1, ([id]) => [closeRun(root, id), writeHandoff(root, id), exposure(id), checksNotice(), branchesReport(root, id)].filter(Boolean).join("\n")],
  branches: [0, ([id]) => branchesReport(root, id)],
  memory: [0, () => memoryStatus(root)],
  remember: [2, ([kind, ...words]) => `added ${remember(root, kind, words.join(" "))}`],
  release: [1, ([id]) => releaseRun(root, id)],
};

/** Personal data in the run's committed files, or "". An optional step: a failure is shown, not thrown. */
function exposure(id) {
  try {
    const found = runFileExposure(root, id);
    return found.length ? `personal data in the run files (replace with relative paths before committing):\n${found.join("\n")}` : "";
  } catch (error) {
    return "personal-data check could not run (the run folder is unreadable)"; // no error text: it would carry an absolute path
  }
}

/** The reminder that the project has no checks, or "". An optional step: a failure is shown, not thrown. */
function checksNotice() {
  try {
    return missingChecksNotice(config().checks);
  } catch (error) {
    return `project checks not read: ${error.message}`;
  }
}

function main() {
  const { values, positionals } = parseArgs({
    allowPositionals: true,
    options: { "user-approved": { type: "boolean", default: false }, worktree: { type: "boolean", default: false } },
  });
  const [name, ...args] = positionals;
  const entry = COMMANDS[name];
  if (!entry || args.length < entry[0]) return fail(`usage: ${Object.keys(COMMANDS).join(" | ")} (see ${COORDINATOR_FILE})`);
  return entry[1](args, values);
}

try {
  console.log(main());
} catch (error) {
  console.log(fail(`error: ${error.message}`));
}
