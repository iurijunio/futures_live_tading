# Review of the LondonStrategyEdge export (folder B)

Scope: inventory, column and time conventions, and data quality of the LondonStrategyEdge
parquet export (`C:\Users\mrRobot\Documents\LSE-exportacao`). Read-only; no file in that folder was modified.
Checks were run with helper scripts kept outside the folder (temp dir, Python 3.13 `-I`, pyarrow 26).

## 1. Inventory

Twelve parquet files, one 1-minute series per product. Each product is split in two files at a
boundary date (no per-day or per-month chunks). Sizes are on disk.

| File | Rows | Bar time range (UTC) | Size |
|---|---|---|---|
| `futures_NQ.F_1m.parquet` | 2,476,573 | 2016-05-29 22:01 to 2023-07-23 23:59 | 33.9 MB |
| `futures_NQ.F_1m (1).parquet` | 1,141,027 | 2023-06-23 00:00 to 2026-09-15 23:59 | 16.9 MB |
| `futures_ES.F_1m.parquet` | 2,471,672 | 2016-05-29 22:01 to 2023-06-22 23:59 | 29.1 MB |
| `futures_ES.F_1m (1).parquet` | 1,142,089 | 2023-06-22 00:00 to 2026-09-15 23:59 | 14.6 MB |
| `MICRONASDAQ100_futures_1m_2019-01-05_2019-09-20.parquet` | 130,481 | 2019-05-05 22:12 to 2019-09-20 20:59 | 2.1 MB |
| `MICRONASDAQ100_futures_1m_2019-09-20_2026-10-28.parquet` | 2,497,509 | 2019-09-19 22:00 to 2026-10-28 20:59 | 45.9 MB |
| `MICROSP500_futures_1m_2019-05-05_2019-09-14.parquet` | 125,590 | 2019-05-05 22:00 to 2019-09-13 20:59 | 1.8 MB |
| `MICROSP500_futures_1m_2019-09-14_2026-10-28.parquet` | 2,498,936 | 2019-09-15 22:00 to 2026-10-28 20:59 | 38.9 MB |
| `GOLD_futures_1m_2017-04-01_2019-07-27.parquet` | 794,288 | 2017-04-02 22:00 to 2019-07-26 20:59 | 11.3 MB |
| `GOLD_futures_1m_2019-07-27_2026-10-29.parquet` | 2,498,417 | 2019-07-28 22:00 to 2026-10-29 14:29 | 38.7 MB |
| `DOW_futures_1m_2017-04-03_2019-08-15.parquet` | 815,442 | 2017-04-02 22:00 to 2019-08-15 20:59 | 12.2 MB |
| `DOW_futures_1m_2019-08-15_2026-10-29.parquet` | 2,499,870 | 2019-08-14 22:00 to 2026-10-29 14:42 | 39.8 MB |

- Instruments: NQ (E-mini Nasdaq), ES (E-mini S&P), MNQ (file name `MICRONASDAQ100`), MES (`MICROSP500`), GC (`GOLD`), YM (`DOW`).
- Producer: ClickHouse (`created_by` in the parquet metadata).
- Only NQ and ES are "continuous front" (`symbol` column = `NQ.F` / `ES.F`). Overlaps: NQ 2023-06-23 to 2023-07-23 (both files); MNQ 2019-09-19 22:00 to 2019-09-20 20:59 (both files).
- The other products (ES, GOLD, DOW, MES) were only checked by metadata (rows, range), not by the quality checks in section 3.

## 2. Columns and conventions

| Item | NQ / ES files | MNQ / MES / GC / YM files |
|---|---|---|
| Timestamp column | `ts`, `timestamp[us, tz=UTC]` | `time`, `timestamp[ms, tz=UTC]` |
| Prices | `open`, `high`, `low`, `close` as double | same |
| Volume | `volume` double (tick volume, min 1) | same |
| Extra | `symbol` string (`NQ.F`, `ES.F`) | `trades` uint64 (not checked) |
| Time zone | UTC | UTC |
| Bar convention | **bar OPEN** (see below) | **bar OPEN** |

**Time convention (verified from data).** Stamps are UTC and mark the bar open. In the MNQ file, the
first stamp of each session is 18:00 ET (1,829 / 1,828 / 1,828 bars at 18:02 / 18:01 / 18:00 ET) and
there are no stamps at 17:xx ET, so the 17:00-18:00 ET break has no bar opening in it. In the NQ
front file there is one stray bar at 17:00 ET in 2016-2023. If the stamps were bar close, the first bar
would be at 18:01 ET, which is not what the data shows.

Other conventions:
- All timestamps fall on whole minutes (no seconds or sub-second parts).
- Prices are double, not int64 x 100. Tick multiples (0.25) were not checked.
- Contract identity: NQ/ES are unnamed front-month continuous series with no expiry shown. The
  quarterly rolls in `futures_NQ.F_1m (1).parquet` show raw, unadjusted jumps at 00:00 UTC on roll
  dates (e.g. 2023-09-11 +197.25, 2023-12-11 +209.25, 2024-03-11 +247.5, 2024-06-17 +261.25,
  2024-12-17 +296.75). The older NQ file has raw jumps too (2022-12-12 +114.25, 2023-03-13 +121.25,
  2023-06-12 +178.25). So NQ is a raw stitched series, not back-adjusted. The MNQ file has no roll
  jumps of that size, so its adjustment (raw, back-adjusted or single contract) is not determined.

## 3. Quality

Checks on the four NQ/MNQ files (both halves of each):

| Check | Result |
|---|---|
| Duplicate timestamps | 0 |
| Unsorted rows | 0 |
| OHLC incoherence (low > min(o,c), high < max(o,c), high < low) | 0 |
| NaN prices | 0 |
| Zero-volume bars | 0 (min volume 1) |
| Overlap between halves | NQ 2023-06-23 to 07-23: 28,508 bars, all identical. MNQ 2019-09-19/20: 1,352 bars, all identical |

**Gaps longer than 5 minutes.** Classified against the CME calendar, the daily 17:00-18:00 ET break,
the weekend (Fri 17:00 ET to Sun 18:00 ET), and early closes (halt 13:00-18:00 ET on holidays).
Full-day holidays are not in the calendar, so they appear as "unexplained".

| File | Gaps > 5 min | Daily break | Weekend | Early close | Unexplained |
|---|---|---|---|---|---|
| MNQ 2019-09-19 to 2026-10-28 | 2,466 | 1,406 | 344 | 42 | 674 |
| MNQ 2019-05-05 to 2019-09-20 | 310 | 75 | 19 | 3 | 213 |
| NQ 2016-05-29 to 2023-07-23 | 3,778 | 1,408 | 348 | 43 | 1,979 |
| NQ 2023-06-23 to 2026-09-15 | 850 | 638 | 158 | 20 | 34 |

Recent weeks (MNQ, 2026-09-01 to 2026-10-28): six unexplained gaps (ET):
- Mon 2026-10-05 18:50 to 20:01 (71 min)
- Fri 2026-10-09 17:00 to Mon 2026-10-12 14:35 (4,175 min): Sunday open missing
- Wed 2026-10-14 17:00 to 18:17 (77 min): break extended
- Fri 2026-10-16 09:31 to 09:59 (28 min), 10:00 to 10:08 (8 min), 11:07 to 11:16 (9 min)

Also in MNQ: a single 196.25 point drop at 2026-10-14 12:30 UTC (08:30 ET). Could be real or a bad print; not verified.

NQ front file, since 2026-08-01: no unexplained gaps.

Other notes:
- Gaps in the older periods (2016-2023) are numerous. Most are probably thin overnight trading or holidays. Not analysed in detail.
- Trading halts at the start of Sunday (weekend) sessions and some mid-week short gaps are present but not separated by cause.

## 4. Not determined

- Whether MNQ is raw, back-adjusted or a single contract (no 100+ point roll jumps, but no contract field either).
- Source of the feed (ClickHouse import from which vendor) and whether the stamps are close-stamped at the source.
- Quality of ES, GOLD, DOW and MES beyond row counts and date ranges.
- Full-day CME holidays in the gap list (not in the calendar used).
- Whether the 196-point MNQ drop on 2026-10-14 is real.
- Whether these files match the owner's own NinjaTrader history: not compared (no NT history in scope).

## MNQ: NinjaTrader export vs LSE

Compared the 31 MNQ contract files of the NinjaTrader export (V2 folder, data files only) against the
LSE `MICRONASDAQ100` parquet pair. Both were aligned to bar-open UTC and to int prices (price x 4 =
ticks, x 25 = int x100). Overlap window: 2019-05-05 22:12 UTC to 2026-10-28 20:59 UTC, with the
17:00-18:00 ET break excluded.

### Format and conventions (A)

- One CSV-like TXT per contract, `yyyyMMdd HHmmss;open;high;low;close;volume`, CRLF, no header.
- Stamp is bar CLOSE in UTC. Verified: no stamps at 17:xx ET, session starts at 18:01 ET in both
  EST and EDT periods. Alignment to open is stamp minus 1 minute.
- Prices: decimal, all multiples of 0.25, no non-tick values in 2.6M bars.
- Volume: integer, minimum 1.
- Not stitched: one file per contract, unadjusted. Front series built here by taking, for each minute,
  the earliest-expiring contract that has a bar (the roll happens about 8 days before expiry).

### Coverage (overlap window, after break exclusion)

| Item | Count |
|---|---|
| Common minutes | 2,619,655 |
| Only in A | 14,914 |
| Only in B | 6,983 |

Only-A minutes by year: 2019 3,160; 2020 5,607; 2021 1,474; 2022 2,603; 2023 71; 2024 97; 2025 412; 2026 1,490.
Only-B minutes by year: 2019 2,508; 2020 1,719; 2021 338; 2022 694; 2023 9; 2024 73; 2025 24; 2026 1,618.

### Time alignment check

Shifting A's open minute by a constant, OHLC identical rate on common minutes:

| Shift | Identical OHLC |
|---|---|
| -60 min | 0.01% |
| -1 min | 0.04% |
| 0 (A close minus 1 min) | 7.41% |
| +1 min | 0.04% |
| +60 min | 0.01% |

Zero shift is the only match; the open-alignment is the correct convention and there is no convention mismatch.

### Roll windows

Both sides change contract. In the roll windows B's prices match no single A contract (per-day match 0%),
and outside them B equals the A front contract within 2 ticks on about 97% of days. This was found for
205 days (about 2.5 days per quarterly roll, 206,533 minutes). Those minutes are reported separately below.

### Price and volume agreement (common minutes)

| Group | Minutes | OHLCV identical | OHLC identical, volume differs | Prices off 1-2 ticks | Prices off >2 ticks | All 4 prices equal | Close equal |
|---|---|---|---|---|---|---|---|
| All overlap | 2,619,655 | 0.27% | 7.14% | 77.97% | 14.61% | 7.41% | 36.7% |
| Non-roll | 2,413,122 | 0.28% | 7.53% | 82.29% | 9.89% | 7.81% | 38.7% |
| Roll windows | 206,533 | 0.17% | 2.57% | 27.50% | 69.76% | 2.74% | 13.2% |

Non-roll by year (OHLCV identical / OHLC identical volume differs / off 1-2 ticks / off >2 ticks):

| Year | Minutes | OHLCV identical | Vol differs | 1-2 ticks | >2 ticks |
|---|---|---|---|---|---|
| 2019 | 204,548 | 2.75% | 9.71% | 82.15% | 5.39% |
| 2020 | 306,662 | 0.18% | 8.15% | 83.12% | 8.55% |
| 2021 | 321,679 | 0.09% | 8.09% | 84.71% | 7.11% |
| 2022 | 316,369 | 0.01% | 7.24% | 82.12% | 10.63% |
| 2023 | 329,611 | 0.05% | 7.98% | 85.78% | 6.20% |
| 2024 | 331,418 | 0.02% | 7.26% | 83.21% | 9.52% |
| 2025 | 326,152 | 0.00% | 6.56% | 79.68% | 13.76% |
| 2026 | 276,683 | 0.03% | 5.84% | 76.70% | 17.43% |

Per field (non-roll): open equal 39.3%, high 41.6%, low 41.5%, close 38.7%. Differences are
symmetric (A higher and A lower about equally often, mean difference near 0 ticks), so this is
bar-level noise, not a constant bias.

Volume: A is about 1.37 times B in every year (sum ratio 1.37-1.38; per-bar median 1.37). Volume
is never equal on 92.7% of bars. This is a systematic counting difference.

### Worst non-roll examples (open UTC; A in ticks, B in ticks)

| Time (UTC) | Contract | A O/H/L/C, volume | B O/H/L/C, volume |
|---|---|---|---|
| 2026-10-14 12:30 | 12-26 | 123369/123407/122573/122581, 14399 | 122585/122587/122579/122581, 7 |
| 2026-10-15 12:30 | 12-26 | 119328/119407/118813/119089, 12018 | 119094/119096/119079/119086, 43 |
| 2026-10-14 13:38 | 12-26 | 122039/122300/121992/122297, 17526 | 122297/122302/122289/122298, 292 |
| 2026-10-15 13:39 | 12-26 | 119061/119347/119025/119321, 17191 | 119326/119332/119315/119321, 144 |
| 2022-09-21 18:00 | 12-22 | 48130/48271/47492/47503, 11304 | 48130/48130/48130/48130, 1 |

The worst cases are high-volume minutes (08:30 ET releases). B shows far less volume and a
narrower range there; the 2022-09-21 18:00 bar in B is a single flat print.

### Anomalies on the A side

- 2026-01-25 to 01-27 (V2 03-26 file): A has a near-empty day (about 21 hours missing on 2026-01-26 ET).
  These minutes fall in the flagged roll windows, so they are excluded from the non-roll figures.
