# Architecture review of commit e182f03

Independent review (Claude agent, read-only), 2026-12-14. Verdict: sound with corrections.

1. blocking - Diagram breaks its own rule: architecture.md:3 says services talk only through NATS, but SR --> RG --> EX
   are direct links. Constitution.md:45: every order goes through risk_guard; no path from the gateway through
   risk_guard is drawn. Route SR -> NATS -> RG -> NATS -> EX; gateway orders go to risk_guard, never to execution;
   draw EX -> RG fills/positions feedback for the daily loss stop.
2. blocking - No security: nats.conf has no auth; bar_store.write accepts `force` from any client
   (contracts/bar_store/messages.py:83); 005 spec:70 says only the owner forces, through the manual command. Needs
   NATS users with per-subject permissions, gateway auth (token or mTLS, localhost/LAN), force and order subjects
   closed to all but the owner. Owner decisions.
3. should-fix - "No rewrite" overstated: only one request/reply pair exists (history_backfill -> bar_store,
   store/client.py:67, bar_store/bus/nats_bus.py:33-36). Orders are bridge TCP only (003 spec:7-9); 003 plan is a
   template; sim-execution and risk-guard have no specs. Their specs must define NATS subjects.
4. should-fix - "alerts.*" is one subject, `alerts.history_backfill`, core NATS publish (store/alerts.py:46), no
   JetStream: a gateway that is down loses alerts. Plan a JetStream stream for alerts and later fills/positions.
5. should-fix - The manual command is a separate process with its own connections (command.py:20-36, 86). Serving it
   over NATS is real work: jobs while the schedule runs; a range takes minutes, longer than the request timeout.
   Long commands reply with a job id and publish progress/done events.
6. should-fix - Request/reply does not fit WebSocket streaming; split reads into queries (request/reply) and streams
   (subscriptions, JetStream or KV).
7. should-fix - `--force` after a `final_day_guard` alert is a recurring operator action (005 spec:67-70), not only
   diagnosis.
8. should-fix - The memory rule clashes with approved 005 (spec:70, :75) and is unclear next to memory line on "no
   gateway service" (NT8 gateway). Scope it to new features from sim-execution on; 005 manual command is a known
   exception owned by a future task.
9. should-fix - Constitution not updated: constitution.md:27-28 calls the service `execution`, not `sim_execution`;
   service_supervisor and api_gateway missing. prd.md:7 asks for a real account "without a rewrite".
10. minor - service_kit has only logging.py; drop "headers".
11. minor - Diagram omits: HB<->NATS two-way; account allowlist (003 spec:10, constitution:53); strategy_runner
    warm-up from Parquet via DuckDB (constitution:44); alert consumers; kill switch as an operator request.
12. minor - service-supervisor is new scope; constitution.md:33 already mentions service run files in infra/ (systemd
    or a Windows service manager may be enough). api-gateway after strategy-runner is fine if the next specs pin
    their subjects: order intent, order state, positions, kill switch, job/progress events.
13. minor - "Rule from now on" repeats memory.md and belongs in the constitution.

## Open decisions for the owner
- Gateway and frontend now or later; service-supervisor or OS service managers.
- Security: NATS auth and per-subject permissions; gateway auth and exposure (localhost, LAN, remote).
- Whether `force` and manual orders may ever come from the UI, or stay CLI-only.
- Constitution amendment: service list, `execution` vs `sim_execution`, the operator-action rule, and whether it
  applies to approved 005.
- Alerts and order events in JetStream now (contracts change in sim-execution) or later.
- Whether commit e182f03 stays (approved) or is reverted.
