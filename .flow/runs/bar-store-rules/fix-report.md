VERDICT: pass
EVIDENCE: `%APPDATA%/Python/Python313/Scripts/uv.exe run pytest -q && %APPDATA%/Python/Python313/Scripts/uv.exe run ruff check . && %APPDATA%/Python/Python313/Scripts/uv.exe run ruff format --check . && node .flow/lib/cli.mjs check && %APPDATA%/Python/Python313/Scripts/uv.exe run pytest packages/domain/tests/bar_quality/test_benchmark.py -q -s && %APPDATA%/Python/Python313/Scripts/uv.exe run python <temp>/flow-bar-store-rules/repro_early_close.py && %APPDATA%/Python/Python313/Scripts/uv.exe run python <temp>/flow-bar-store-rules/repro_volume_spike.py` -> `157 passed in 9.06s`; `All checks passed!`; `170 files already formatted`; `check ok`; `350000 bars: 3.430s`, `1 passed in 4.75s`; early close `outlier: True | segment: ('normal', datetime.date(2026, 11, 27))` with and without the row; volume spike `flags on last bar: ('volume_spike',)`.
BLOCKING:
- none
MINOR:
- fixed: packages/domain/src/domain/bar_quality/context.py:28-37 - early-close rows now share one normal segment; only `holiday_closed` rows split it per bar.
- fixed: packages/domain/src/domain/bar_quality/flags.py:93,190-208 - same-minute volume history now folds earlier bars of the batch as well as prior context.
- fixed: packages/domain/tests/bar_quality/test_bar_quality.py:103,120,181 - added early-close outlier, missing-minutes segment and 21-day batch spike tests, and strengthened the weekend/holiday tests with segment assertions.
- fixed: pyproject.toml:25 and packages/domain/tests/bar_quality/test_benchmark.py:19,71 - registered and applied the `slow` marker, kept it in the default run, raised the limit to 30 s and kept the printed time.
- fixed: packages/domain/src/domain/bar_quality/models.py:37 and packages/domain/src/domain/bar_quality/context.py:44,51 - `CalendarMismatch` now names the calendar group as well as the row and source.
- not fixed: packages/domain/src/domain/bar_quality/models.py:32-39 - the calendar file name is not available inside pure `domain`; passing it needs a contracts/service API decision.
- not fixed: packages/bridge_client/tests/test_client_connection.py:101 - one full-suite run saw `assert 1 >= 2` in the heartbeat timing test; it passed alone and on the next full run, and it is outside this task's files.
- The task named `.flow/skills/<name>.md`, but those files are absent here; skills were read from `.pi/skills/<name>/SKILL.md`.
- `uv` is not on PATH here; commands used `%APPDATA%/Python/Python313/Scripts/uv.exe`.
SUGGEST:
- Give the bridge heartbeat test a larger wait or a tolerate-one-heartbeat assertion in its own fix so a loaded CI machine does not flake it.
- Add the 40-line function check to `scripts/check_static.py` and `.flow/config.json`; ruff checks style but not the code standard's function-size limit.
