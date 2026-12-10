// Which files each mechanical check reads. One owner for the lists, the "this is a test" rule, the
// comment rule and the marker of a deliberate constant.
import { extname } from "node:path";
import { FLOW_DIR, RUNS_DIR } from "../run/paths.mjs";

export const CODE_EXTENSIONS = new Set([
  ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".py", ".css", ".scss", ".html", ".vue", ".svelte", ".go", ".rs", ".java", ".cs",
]);
const TEXT_EXTENSIONS = new Set([
  ...CODE_EXTENSIONS, ".md", ".txt", ".json", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".sh", ".ps1", ".bat", ".cmd", ".sql", ".xml",
]);
const TEST_DIRS = new Set(["test", "tests", "__tests__", "spec"]);
const TEST_NAME = /(\.|_)(test|spec)\.[a-z]+$|^test_[^/]*\.py$|^conftest\.py$/i;
const STYLE_EXTENSIONS = new Set([".css", ".scss"]);
const MARKUP_EXTENSIONS = new Set([".html", ".vue", ".svelte"]);

export const STATIC_OK = "static-ok:";
/** A line the author marked as a deliberate constant. */
export const isMarkedLine = (line) => line.includes(STATIC_OK);

export const isCode = (file) => CODE_EXTENSIONS.has(extname(file));
export const isText = (file) => TEXT_EXTENSIONS.has(extname(file));

const normalize = (file) => file.replace(/\\/g, "/");
const HARNESS_PREFIX = `${FLOW_DIR}/`;
const RUNS_PREFIX = `${FLOW_DIR}/${RUNS_DIR}/`;
/** The harness's installed files are not the project's code; the run's tasks and reports are its content. */
export const isHarnessFile = (file) => normalize(file).startsWith(HARNESS_PREFIX) && !normalize(file).startsWith(RUNS_PREFIX);

export function isTestFile(file) {
  const parts = normalize(file).split("/");
  return parts.slice(0, -1).some((dir) => TEST_DIRS.has(dir.toLowerCase())) || TEST_NAME.test(parts.at(-1));
}

/** A whole-line comment. A `#` or `*` starts one only in languages where it means that (not a CSS selector). */
export function isCommentLine(file, line) {
  const ext = extname(file);
  const starts = STYLE_EXTENSIONS.has(ext) ? ["/*", "*", "//"] : MARKUP_EXTENSIONS.has(ext) ? ["<!--", "//", "/*", "*"] : ext === ".py" ? ["#"] : ["//", "/*", "*", "#", "--"];
  const trimmed = line.trimStart();
  return starts.some((start) => trimmed.startsWith(start));
}
