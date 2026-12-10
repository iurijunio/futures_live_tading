VERDICT: pass
EVIDENCE: csc via C:\Users\user\AppData\Local\Temp\flow-nt-bridge-addon\compile.sh (all bridge/ninjatrader/addon/*.cs, /target:library, NinjaTrader.Core.dll, NinjaTrader.Gui.dll, Newtonsoft.Json.dll and .NET 4 WPF refs) -> COMPILE_OK; `%APPDATA%/Python/Python313/Scripts/uv.exe run python scripts/check_bridge.py --fake` -> 8 PASS lines ending `PASS live_equals_history: 3 live bars, 4 history bars`; `uv run pytest -q` -> `88 passed in 3.32s`; `uv run ruff check .` -> `All checks passed!`; `uv run ruff format --check .` -> `95 files already formatted`; `node .flow/lib/cli.mjs check` -> `check ok`
BLOCKING:
- none
MINOR:
- The task named `.flow/skills/<name>.md`; those files are absent in this worktree, so the matching `.pi/skills/<name>/SKILL.md` files were read instead.
- `bridge/ninjatrader/` did not exist; it was created with the AddOn sources and README.
- Reflection on the installed NinjaTrader.Core.dll 8.1.9.0 showed `TradingHours.GetEthRth` returns null, so the ETH templates present on disk (`CME US Index Futures ETH`, `CME Commodities ETH`) are selected by symbol instead.
SUGGEST:
- Add a repo script and CI step for the Roslyn compile of the AddOn: it is a repeated manual step and currently only a temporary script exists.
- Add one pytest case that invokes `scripts/check_bridge.py --fake`, so the AC21 runner is covered by `uv run pytest` on Linux too.
