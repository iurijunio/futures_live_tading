# Review: nt-bridge platform probe

Review the changes in this feature worktree (`bridge/ninjatrader/probe/`) against
`docs/features/002-nt-bridge/tasks/001-platform-probe.md` and the "To verify on the real platform
first" section of `docs/features/002-nt-bridge/spec.md`.

This code runs inside the owner's NinjaTrader. Check in particular:
- No order, account or network listener code.
- It compiles against the installed NinjaTrader DLLs (`C:/Program Files/NinjaTrader 8/bin`) if a C#
  compiler is available; show the command and output. Do not copy anything into the NinjaTrader
  folders.
- API calls are real NinjaScript APIs; handlers and requests are released on Terminated; logging is
  thread-safe and cannot crash or block NinjaTrader.
- Each of the four questions can actually be answered from the log by following the README. Merge
  policy is set to do-not-merge on every request.

Report blocking problems and minor ones separately, with EVIDENCE.
