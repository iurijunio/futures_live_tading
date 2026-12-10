# Task: AddOn market data

## Goal
History, live closed bars and feed status in the AddOn (AC7-AC14, AC18, AC19), following "Bar rules"
in `docs/features/002-nt-bridge/spec.md` and the results of the platform probe.

## Files
- `bridge/ninjatrader/addon/MarketData/`.

- AC22 and AC23: low-latency closing and late ticks.

## Limits
- No orders or account access.
- Time conversion lives in a single class.

## Done when
- Requests force do-not-merge, Last prices and the ETH trading hours of the instrument.
- The forming bar and partially observed minutes are never sent.
- Chunks hold at most 1000 bars and `history_end` carries the count.
- Simulated and Playback connections are refused.
