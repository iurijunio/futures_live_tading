VERDICT: pass
EVIDENCE: `%APPDATA%/Python/Python313/Scripts/uv.exe run pytest -q && %APPDATA%/Python/Python313/Scripts/uv.exe run ruff check . && %APPDATA%/Python/Python313/Scripts/uv.exe run ruff format --check . && node .flow/lib/cli.mjs check` -> `186 passed in 8.30s`; `All checks passed!`; `188 files already formatted`; `check ok`. Repro scripts after the fix: `<temp>/flow-bar-store-status/probe_status.py` -> `unknown-year day kind: normal`, `unknown-year day reason: None`, `final mark of a different day: no_data`, `final mark of another contract: no_data`; `<temp>/flow-bar-store-status/probe_break_bar_fixed.py` -> `one bar in the daily break: day=no_data bar_minutes=1`; `<temp>/flow-bar-store-status/probe_gaps.py` -> `partial fill (2 of 5 minutes): False`, `fill time overwritten: 2026-01-06 12:20:00+00:00`; `<temp>/flow-bar-store-status/probe_fuzz.py` -> `algebra fuzz: ok`, `partition fuzz: ok`; `<temp>/flow-bar-store-status/probe_day_fuzz.py` -> `day invariants fuzz: ok`, `market_wide_gap fuzz: ok`, `fragmented one contract-year: 0.098s for 261 days`.
BLOCKING:
- none
MINOR:
- fixed: packages/domain/src/domain/calendar/holidays.py:44 and packages/domain/src/domain/bar_status/day_status.py:145 - unknown calendar years now have no irregular reason and report `kind=normal`.
- fixed: packages/domain/src/domain/bar_status/day_status.py:200 - day bars come from stored ranges intersected with the session, so an out-of-session bar still shows as `bar` but does not make the day `complete`.
- fixed: packages/domain/src/domain/bar_status/known_gaps.py:58 - final marks are ignored unless their contract and trade date match the reported day.
- fixed: packages/domain/src/domain/bar_status/known_gaps.py:39 - partial fills shrink the remaining gap and leave `filled_at` unset; a full fill sets it once and later fills do not overwrite it.
- fixed: packages/domain/src/domain/bar_status/minute_status.py:183 - `unverified_last_day` is implemented once and called by both minute and day status.
- fixed: packages/domain/tests/bar_status/test_day_priority.py:160 - day priority tests now cover all eleven adjacent pairs of the spec table.
- observed: `<temp>/flow-bar-store-status/probe_break_bar.py:18` - its `BREAK` is 60 minutes after the session open, not a daily break, so it still prints `complete`; the corrected probe and `test_review_regressions.py` prove the intended rule.
SUGGEST:
- Add a small AST check for the 40-line function limit to `scripts/check_static.py` and CI: ruff enforces imports, lint and formatting but not function size, which had to be checked by hand again after splitting the priority fixtures.
