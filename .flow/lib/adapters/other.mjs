// Any other coordinator: it only gets the AGENTS.md pointer. No hard guard, no token reader.
export const other = {
  roles: ["coordinator"],
  generatesFiles: false,
  modelPattern: /./,
  modelExample: "anything",
  guard: "none (instructions only; nothing blocks a forbidden command)",
  baseGuard: "nothing blocks a forbidden command",
  skillsDir: null,
  marker: null,
  usage: () => null,
  probe: null,
  render: () => ({ files: {}, merges: {} }),
};
