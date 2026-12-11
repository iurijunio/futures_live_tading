# Task: batch checks and quality flags

## Goal
Every reject rule and flag rule of the spec's "Write rules" and "Checks" sections exists once, as
pure code in `domain`, covering the rule side of AC4, AC5, AC9, AC11, AC12, AC13 and AC14 of
`docs/features/004-bar-store/spec.md`.

## Files
- `packages/domain/src/domain/batch_checks/` - whole minute, duplicate in batch, contract life
  (names the contract and its first or last minute), live bar, wrong contract, missing fetch record,
  final mark fetched before the day's close, 5% guard on final days (gap fills do not count;
  `force` bypasses it).
- `packages/domain/src/domain/bar_quality/` - `zero_volume`, `suspect`, `outlier` (with session
  segments), `volume_spike`, `stale`, `calendar_mismatch` (names the calendar row). Each takes the
  batch plus a context of prior bars; thresholds come from the registry.
- Tests mirroring both folders.

## Limits
- Structural checks (OHLC, tick grid, volume sign) stay in `contracts.validate_bar`; do not copy them.
- No I/O, no clock, no symbol in code. No new dependency.

## Done when
- `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` pass.
- One test per reject rule and per flag, including: the first bar after a weekend or holiday is not
  an outlier; a stale run that started in the context continues into the batch; the 5% guard counts
  changed bars only.
- A rules run over 350,000 bars of one contract-year finishes in under 10 s on the test machine
  (print the time in the report).
