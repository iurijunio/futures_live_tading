// What the guards must know about each agent tool, without loading its adapter: the command that starts
// it and the folder of its global config. Every tool the guards must recognize, with or without an adapter.
export const AGENT_IDENTITY = {
  pi: { command: "pi", globalConfigDir: ".pi" },
  opencode: { command: "opencode", globalConfigDir: ".config/opencode" },
  claude: { command: "claude", globalConfigDir: ".claude" },
  codex: { command: "codex", globalConfigDir: ".codex" },
};
