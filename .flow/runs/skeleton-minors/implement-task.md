# Bugfix: project-skeleton review minors

## Goal
1. `packages/contracts/src/contracts/bars.py`:
   - `decode_bar` checks `schema_version` BEFORE decoding into `BarMessage`, so a payload with another
     version and a different shape raises `UnknownSchemaVersionError`, not `msgspec.ValidationError`.
     A malformed payload of the current version still raises `msgspec.ValidationError`.
   - `encode_bar` raises `UnknownSchemaVersionError` when `bar.schema_version != SCHEMA_VERSION`.
   - Add a docstring stating the units: `ts` is the bar open time in UTC epoch nanoseconds;
     `open`/`high`/`low`/`close` are int64 prices x100.
2. `pyproject.toml`: add the owner's ruff lint config and make the repo pass it:
   ```toml
   [tool.ruff.lint]
   select = ["E", "F", "W", "I", "N", "B", "BLE", "S110", "SIM", "UP", "PL", "RUF"]

   [tool.ruff.lint.pylint]
   max-args = 5
   max-statements = 30
   max-branches = 10
   ```
   Fix violations in the code. `noqa` only with a written reason on the same line.
3. `infra/nats/README.md`: add a concrete Linux install and run example (download a pinned release
   from GitHub, put the binary on PATH, start it with `infra/nats/nats.conf`).

## Files
The three above, `packages/contracts/tests/test_bars.py` (tests for the new decode and encode
behaviour), and any file ruff flags.

## Limits
No new dependencies, no behaviour change beyond the above, no change to the wire format.

## Done when
- `uv run pytest`, `uv run ruff check .` and `uv run ruff format --check .` all pass.
- New tests cover: other version with a different shape on decode; non-current version on encode.
- `uv` may not be on PATH: `%APPDATA%/Python/Python313/Scripts/uv.exe`.
