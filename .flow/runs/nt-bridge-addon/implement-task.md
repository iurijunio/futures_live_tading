# Task: NinjaTrader AddOn and check script

Do these task files in order. All are in this worktree:
1. `docs/features/002-nt-bridge/tasks/004-addon-server.md`
2. `docs/features/002-nt-bridge/tasks/005-addon-market-data.md`
3. `docs/features/002-nt-bridge/tasks/006-check-script.md`

Read first: `docs/features/002-nt-bridge/spec.md`, `plan.md`, and
`docs/research/nt8-probe-results.md` (measured platform behaviour; follow it).
The protocol as built is in `packages/contracts/src/contracts/bridge/` with sample frames in
`packages/contracts/fixtures/bridge/`; the client and fake bridge are in `packages/bridge_client/`.
Working NinjaScript examples of BarsRequest, menu, logging and connection events:
`C:/Users/mrRobot/orca/workspaces/futures_live_tading/nt-bridge-probe/bridge/ninjatrader/probe/BridgeProbe.cs`
(read only). Live updates come from `BarsRequest.Update`; do not filter by sender.

## Compile
Compile all AddOn files together and show the output:
Roslyn `C:/Program Files (x86)/Microsoft Visual Studio/2019/BuildTools/MSBuild/Current/Bin/Roslyn/csc.exe`,
`/target:library`, referencing `NinjaTrader.Core.dll` and `NinjaTrader.Gui.dll` in
`C:/Program Files/NinjaTrader 8/bin`, plus System, System.Core, System.Xaml and the .NET 4 WPF
assemblies; add what else you need from the framework or the NinjaTrader folder. NinjaTrader
compiles with its own references, so prefer assemblies it already loads (check how it serializes
JSON before adding any library).

## Limits
- Never copy anything into the NinjaTrader folders and never start NinjaTrader.
- No order or account code.
- The limits of each task file apply.

## Done when
- The done-when of the three task files holds and the AddOn compiles with no errors.
- The README lists exactly which files to copy where, how to set the token, and what the owner must
  check by hand.
- `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` pass
  (`uv` may not be on PATH: `%APPDATA%/Python/Python313/Scripts/uv.exe`).
