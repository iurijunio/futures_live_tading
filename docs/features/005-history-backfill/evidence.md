# Evidence: history-backfill

Real runs on the owner's Windows machine, with NinjaTrader 8 connected, on 2026-12-15.

## Full MNQ load from zero
Run on the code of `03f28b7`, from an empty store, 20:40:57 to 20:49:41 (8 min 40 s).
33 contracts, 2019-05-06 to 2026-12-15, 3,971,068 bars, no duplicates, no errors in the logs.

| Process | Peak memory | CPU time |
|---|---|---|
| bar_store | 443 MB | 397 s (about 75% of one core) |
| history_backfill | 49 MB | 20 s |
| nats-server | 68 MB | not recorded here |

After a load, on a copy of the full store: `bar_store` opens at 30 MB, writes one day at 49 MB in 0.8 s,
and uses no measurable CPU while idle.

## Daily run
The scheduled run at 20:00 stored the new day in about 10 s: 1,380 bars for MNQ 2026-12 and 2027-03, 421
for 2027-06, no alerts.

## Short days
The full load left four short MNQ days, because NinjaTrader was connected to a history server without
them. The service of `c908ca2` was started on a copy of that store, with NinjaTrader on another server.

| Contract | Day | Before | After |
|---|---|---|---|
| 2026-09 | 2026-08-21 | 122 | 1,380 |
| 2026-12 | 2026-08-21 | 57 | 803 |
| 2026-03 | 2026-01-19 | 0 | 1,140 |
| 2026-03 | 2026-01-20 | 474 | 1,380 |

Peak of that run before its last change: `bar_store` 220 MB, `history_backfill` 33 MB.

## Two downloads compared
Main store against the full load above, before the short days were repaired: 3,967,729 bars in both,
1,823 (0.05%) differ, 261 of them in price and 112 in the close.

## Known limits
- Gaps smaller than half a day are not detected (41 minutes on 2026-06-09 in one download).
- The bar of 2026-12-09 23:59 UTC differs by more than 560 points between downloads (2026-12 and
  2027-03). Which one is right is not known; the store keeps the first it received.
- A server change between two daily runs was only simulated in automated tests.
- Not run on Linux or on the phone.
