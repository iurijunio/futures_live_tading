# AGENTS.md

Self-hosted platform that trades CME micro futures (MNQ, MES, MGC) automatically through
NinjaTrader 8. Backend first, as Python microservices on a NATS bus; frontend later.

## Read first
- `docs/prd.md` - vision, scope, milestones and the feature list in delivery order.
- `docs/constitution.md` - stack, folder boundaries and hard rules. It wins over anything else here.
- `docs/architecture.md` - services, how they connect, what is built, where the frontend plugs in.
- `docs/features/<NNN-slug>/` - spec, plan and task files for each feature.
- `docs/research/` - background research (NinjaTrader integration, stack, broker and data APIs).
- `docs/code-standards.md` - code standard for every file you create or touch.

## Commands
Run from the repo root. Python 3.13, `uv` workspace.
```sh
uv sync
uv run pytest
uv run ruff check .
uv run ruff format --check .
```
CI (`.github/workflows/ci.yml`) runs the same on Windows and Linux.
Local bus: `nats-server -c infra/nats/nats.conf` (install steps in `infra/nats/README.md`).

## Layout
- `packages/domain/` - instruments, prices, CME sessions. Pure: no I/O, no network, no clock.
- `packages/contracts/` - versioned bus messages and NATS subjects. The only place that defines a
  message format.
- `services/<name>/` - one process per service; imports `domain` and `contracts`, never another service.
- `bridge/ninjatrader/` - C# NinjaScript AddOn (Windows only).
- `infra/` - NATS config. `scripts/` - one-off tools.

## Conventions
- Everything in the repo is in English. The owner talks in Portuguese.
- Light by design: memory, CPU and time are acceptance criteria. See "Resource use" in
  `docs/constitution.md`.
- Prices are int64 at price x 100; never float. Timestamps are UTC.
- Orders go only to allowlisted accounts, always through `risk_guard`.
- Strategies come from the sibling project `dataframe_trading`; only live execution runs here.

## Gotchas
- `uv` may not be on PATH on the owner's Windows machine: `%APPDATA%/Python/Python313/Scripts/uv.exe`.
- NinjaTrader 8 runs only on Windows; Linux services reach it over the network through the bridge.
- The free NinjaTrader license trades SIM only, with delayed data.

## Workflow
Work happens on `main` or on `feature/<slug>` branches. The owner checks and approves every commit, merge
and push.
