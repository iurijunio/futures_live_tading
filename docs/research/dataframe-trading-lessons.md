# What to take from dataframe_trading

Study of `C:/Users/mrRobot/Documents/Neturna/dataframe_trading` (MT5, polling), made by a subagent.
Paths below are relative to that project. Check the code before porting anything.

## Copy
| Idea | Where it is there | Feature here |
|---|---|---|
| Re-request from the last stored bar; idempotent insert; newer source wins | `core/captura.py`, `core/ingest.py` | bar-store, history-backfill |
| Re-read the day during the session and again next morning; the broker revises the close overnight | `core/captura.py` | history-backfill |
| Refuse a partial day instead of deleting what is stored | `core/captura.py` | history-backfill |
| Validate OHLC coherence and duplicate timestamps; log every load | `core/ingest.py`, `core/schema.sql` | bar-store |
| Atomic Parquet swap with rollback; single-writer lock | `core/db_manager.py` | bar-store |
| Order journal written and fsynced before sending; state rebuilt from it | `core/diario_ordens.py` | sim-execution |
| Uncertain send: check history before resending | `core/corretora.py`, `core/ordens.py` | sim-execution |
| Stale or partial snapshot allows only protective orders and exits | `core/ordens.py` | sim-execution, risk-guard |
| Daily loss lock at 90% of the limit; kill switch that works without the database | `core/ordens.py`, `core/comandos.py` | risk-guard |
| Warn when live signals diverge from recalculated ones | `core/conferencia_ordens.py` | strategy-runner |
| Supervisor restarts the process with backoff | `captura.bat` | each service |

## Do better
- No exchange holiday calendar: a day never captured looks like a holiday.
- No outlier or zero-volume check.
- The list of bad MNQ sessions in `configs/instruments/mnq.yaml` is never applied to backtests.
- The capture loop treats a source error and an empty answer the same way.
- No contract roll adjustment, and no alert outside the screen.

## Incident worth remembering
A timezone offset applied twice destroyed 77,202 candles (`CHANGELOG.md`, 2026-09-23). Convert to UTC
in one place only, and keep what is needed to rebuild from the source.
