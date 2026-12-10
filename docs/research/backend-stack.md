# Backend stack for a self-hosted CME micro-futures day-trading platform

Scope: market data ingest, historical bar storage with daily append, strategy/signal engine, order execution, risk. Targets: Windows and Linux, solo developer, performance and portability.

Confidence legend: **[verified]** = found in a source during this research; **[unverified]** = from memory or a single weak source, check before relying on it.

---

## 1. Language and framework

### 1.1 Options

| Option | Strengths | Weaknesses for a solo dev |
|---|---|---|
| Python 3.13/3.14 (uv, Polars) | Fast iteration, huge quant/data ecosystem, Polars is strong for bar work. Python 3.14 free-threaded build was approved as officially supported (PEP 779, June 2025) **[verified]** | GIL-free build is supported but still a smaller ecosystem footprint; hot loops need Rust/NumPy/Polars to stay fast; GC/latency jitter on the hot path |
| Rust (tokio, etc.) | Deterministic latency, no GC, strong typing, single static binaries that run on Windows and Linux | Slower iteration, steeper learning curve, more code per strategy, fewer quant libraries |
| Hybrid: Rust core + Python strategies via PyO3 | Hot path (feed handler, order routing, risk checks) in Rust; strategies and research in Python. PyO3 is the standard bridge **[verified via NautilusTrader's architecture]** | Two toolchains, FFI boundary to maintain, more build complexity on Windows |

### 1.2 NautilusTrader

- **Architecture:** Rust-native v2 runtime with a Python API via PyO3. The legacy Cython v1 core is still supported during the v2 release-candidate phase **[verified, PyPI 2.0.0rc2 page]**. Installing from PyPI does not require a Rust toolchain **[verified]**.
- **Version status:** A third-party comparison reports 2.0.0rc4 released 2 September 2026. I could not confirm this on the official repository **[unverified]**. Treat v2 as release-candidate; API may still move. Pin the version.
- **Maturity:** Actively developed, used for both backtesting and live trading, with the same strategy code for both. Backtest/live parity is its main selling point **[verified via docs description]**.
- **License:** The licensing policy (v1.1, 12 Feb 2026) says LGPL, "or later as specified in the source repository". Sources disagree on -only vs -or-later, and some crates are AGPL-3.0-only as well. **Check the LICENSE file and the crate/package metadata before deciding. Possible AGPL implications if you distribute or run it as a network service** **[verified that sources conflict; legal reading is unverified]**.
- **CLA:** Contributions require signing a CLA **[verified]**.

#### Adapters relevant to this project

| Venue / provider | NautilusTrader adapter? | Evidence |
|---|---|---|
| Databento (market data) | **Yes** | Official docs list it as a data provider; a `nautilus-databento` crate exists on docs.rs **[verified]** |
| Interactive Brokers | **Yes** (brokerage, multi-venue) | Listed in the integrations docs **[verified]** |
| Rithmic | **Not found** | Searches returned only the unofficial `rithmic-rs` Rust crate, not a Nautilus adapter **[verified absence in search; the official list was not fully readable, so re-check]** |
| Tradovate | **Not found** | Search returned only CrossTrade and StockSharp connectors **[verified absence in search; re-check]** |
| NinjaTrader | **Not found** | Results were NinjaTrader 8 / IB TWS integration pages and TradersPost, none Nautilus-related **[verified absence in search; re-check]** |

Implication: if your execution broker is Rithmic, Tradovate, or NinjaTrader, you would likely write a custom adapter. Nautilus's adapter guide describes a Rust-native adapter structure, which lowers the cost somewhat **[verified]**.

#### Rithmic specifics (for building an adapter)

- R | Protocol API is built on Google Protocol Buffers, language- and OS-neutral, latency reportedly under 1 ms **[verified, Ironbeam description]**.
- Access is through a broker or vendor (not direct). You need a dev kit, test against Rithmic's test system, pass conformance review, then get production credentials **[verified, Ironbeam]**.
- Cost: a monthly per-user-ID fee exists for R | API+ (about $100/month per User ID per Amp); Protocol pricing not confirmed **[verified for API+ only]**.
- Micro-contract (MNQ/MGC/MES) support in the Protocol API was not confirmed by any source **[unverified]**. Ask the broker.

### 1.3 Other frameworks worth knowing

- **vn.py** (Python, Chinese-market-oriented, has CTP and some CME-adjacent gateways). Check gateway coverage for your broker **[unverified]**.
- **Backtrader / Zipline-reloaded / vectorbt**: research/backtest only, not live execution. Useful for signal research, not for the live engine.
- **CCXT**: crypto-focused; not relevant for CME futures.
- **QuantConnect LEAN** (C#/Python, Windows-friendly): has a NinjaTrader drafts page in search results, but it is a hosted-or-self-hosted engine and not a drop-in for this stack **[unverified scope]**.
- **StockSharp** (.NET): has a Tradovate connector **[verified]**. Viable if you want C#/.NET on Windows.

### 1.4 Recommendation for the language choice

Start **Python-first with Rust where profiling proves it necessary**. Reasons: solo developer, Nautilus provides a Rust engine behind a Python API, Polars handles bar workloads well, and Python 3.14 free-threading is now supported. Put the feed handler and any custom Rithmic/Tradovate adapter in Rust (or in Nautilus's Rust adapter style) only if latency measurements require it. A pure-Rust rewrite is a poor trade for one person unless you already know Rust well.

---

## 2. Time-series storage (OHLCV bars and ticks)

Workload profile: bars are small (1-minute bars across three symbols is roughly 1.6 million rows/year), ticks can be tens of millions of rows per month. Writes are append-mostly, reads are range scans by symbol/time.

| Option | License (core) | Single-machine fit | Windows | Ops weight | Notes |
|---|---|---|---|---|---|
| **DuckDB + Parquet** | MIT | Excellent for historical bars (daily-append as Parquet files partitioned by symbol/date); fast analytic scans | Yes (embedded, no server) | Very low (no server) | Best fit for historical bars and backtests. Weak for high-rate concurrent live tick writes |
| **QuestDB** | Apache 2.0 core, enterprise add-ons | Very strong for time-series ingest. QuestDB's own 2026 benchmark claims 7.1-8.6 M rows/s ingest vs ~1.7 M for ClickHouse on the same box, with ClickHouse winning some large scans **[verified, vendor source]** | Runs on Windows via JVM/binary; Docker more common | Low-medium (one server process) | Good live tick store; SQL via PG wire protocol. Benchmarks are vendor-run; re-test with your schema |
| **TimescaleDB** | Apache 2.0 core, Timescale License for some features (compression/continuous aggregates in some versions) **[unverified exact split]** | Good; Postgres ecosystem familiarity; compression helps storage | Via Docker or native Postgres on Windows | Medium (Postgres ops) | Vendor comparison shows QuestDB ahead on ingest, TimescaleDB ahead on some heavy aggregates **[verified, vendor source]** |
| **ClickHouse** | Apache 2.0 | Very strong analytics; overkill for one machine at this scale | Docker practical; native Windows support weak | Medium-high | Good later if you run large tick research across years |
| **ArcticDB** | BSL-style source-available (check current terms) **[unverified]** | Pandas-oriented versioned store, good for research dataframes | Yes | Low | Useful if your research is pandas-centric; less natural for a live service |

### Recommendation for storage

- **Historical bars:** Parquet files on disk, appended daily, queried through DuckDB (or Polars lazy scans). Simplest, portable, testable, fast enough for a single machine.
- **Live ticks and recent bars:** Start with the Parquet/DuckDB path and a small in-process buffer. Add QuestDB only if tick ingest rate or concurrent-write needs prove DuckDB insufficient.
- Avoid running ClickHouse or TimescaleDB unless you already operate Postgres or ClickHouse.

---

## 3. Inter-service messaging

| Option | License | Latency (published) | Ops weight | Windows | Notes |
|---|---|---|---|---|---|
| **NATS + JetStream** | Apache 2.0 | Sub-ms to low-ms for small messages in published tests; one 2026 blog reported 4.2 ms p50 on a 3-node Raft cluster (persistent) **[weak source]** | Very low: single Go binary | Yes: native `nats-server.exe` from GitHub Releases; Windows service via `sc.exe`; Chocolatey/Scoop **[verified, docs/mirror]** | Best overall fit. Simple, persistent streams, consumer groups, wildcard subjects |
| **ZeroMQ** | LGPL / MPL | Very low (sub-ms, brokerless) | Very low (library, no server) | Yes | No persistence or replay; you build it yourself. Good for in-process or low-level pipes |
| **Redis Streams** | Redis 8 offers AGPL alongside RSALv2/SSPL; check current terms | Sub-ms claims; no reliable 2026 numbers found **[unverified]** | Low-medium | Windows is poor (no official native build; use Docker/WSL) | Useful if you already run Redis for state |
| **gRPC** | Apache 2.0 | Good for request/response, not pub/sub fan-out | Low (code gen) | Yes | Use for synchronous commands (e.g., place order) rather than market-data fan-out |
| **Redpanda** | Redpanda source-available license (BSL-like for some features) **[unverified]** | ~20 ms vs Kafka ~50 ms in one benchmark at 20k msg/s **[weak source]** | High relative to need: Kafka-compatible, multi-broker-oriented | Docker-first; no native Windows path **[unverified]** | Overkill for one machine. Only worth it if you need Kafka API ecosystem |

### Recommendation for messaging

- **NATS with JetStream** as the single bus. One binary, native Windows and Linux, persistence for replay of market data and orders, low ops cost.
- Use **gRPC** (or NATS request/reply) for command paths where you need a response. Keep order acknowledgement and risk checks explicit in the design.
- Use **in-process channels** (Python asyncio queues or Rust channels) inside a single service; reserve the bus for cross-service traffic.
- Skip Redpanda/Kafka unless the team needs Kafka compatibility.

No single 2026 benchmark covers all five systems on one box. Measure on your own hardware with your message sizes before committing.

---

## 4. Deployment and portability

| Approach | Windows | Linux | Pros | Cons |
|---|---|---|---|---|
| **Native binaries** (uv-managed Python venv, Rust release binaries, NATS binary, DuckDB embedded) | Yes. Run as Windows services via NSSM or Task Scheduler; NATS has a native `sc.exe` path | Yes. systemd units | Lowest latency overhead; simplest local debugging; no Docker Desktop overhead on Windows | You manage each dependency per OS; version drift risk |
| **Docker / Docker Compose** | Docker Desktop on Windows uses WSL2 (Hyper-V/WSL backend); extra memory and I/O overhead; file I/O across the WSL boundary is slow for Parquet | Native, fast | One definition for all services; reproducible | Windows overhead; for trading, the extra latency and I/O cost is noticeable |
| **Hybrid** | Native on Windows dev box | Docker on Linux production box | Matches the "performance and portability" goal | Two paths to keep in sync |

Recommendation: **native binaries as the primary path on both OSes**, with a Docker Compose file for Linux production or for NATS/QuestDB if you want them containerized. Keep all services configurable by environment variables and files so they run identically under both. Use `uv` to pin Python and dependencies, and a lockfile per service.

Windows-specific notes:
- Windows Terminal and PowerShell paths: use `pathlib` and avoid hard-coded `/`.
- Market hours and time zones: store timestamps in UTC; CME trades on Central time. Confirm with your data vendor.
- Services as Windows services need a process supervisor (NSSM or a small wrapper) because Windows has no systemd.

---

## 5. Recommended stack for a solo developer

| Layer | Choice | Why |
|---|---|---|
| Language | **Python 3.13 or 3.14** (uv, lockfile) for services; **Rust** only for measured hot paths (feed handler, custom broker adapter) | Speed of development; Python 3.14 free-threading is supported; Rust where latency matters |
| Engine | **NautilusTrader** (pin a version; v2 is RC) | Backtest/live parity; Databento and IB adapters exist. Evaluate license (LGPL vs AGPL) first. Build a Rithmic/Tradovate/NinjaTrader adapter if your broker is one of these |
| Dataframes | **Polars** | Fast, lazy, works with Parquet |
| Historical storage | **Parquet** partitioned by symbol and date; **DuckDB** for queries | Simple, portable, no server |
| Live tick storage | Start with Parquet/DuckDB; add **QuestDB** if ingest needs grow | Avoid early ops overhead |
| Messaging | **NATS + JetStream** (native binary, Windows service) | Single binary, persistence, low ops |
| Sync commands | **gRPC** or NATS request/reply | Explicit acknowledgement for orders |
| Deployment | **Native binaries** on both OSes; **Docker Compose** on Linux prod | Performance on Windows; reproducibility on Linux |
| Config and secrets | Environment files per environment, OS keychain or DPAPI on Windows | Keep credentials out of repo |

---

## 6. Decisions the developer must make

1. **Broker and execution venue.** Rithmic, Tradovate, NinjaTrader, or Interactive Brokers? This determines whether you can use a Nautilus adapter or must write one. Confirm micro-contract (MNQ/MGC/MES) support and API access in writing.
2. **NautilusTrader license acceptance.** Read the LICENSE file for the exact version you will use (LGPL-3.0-only vs -or-later; AGPL crates). Decide whether you are comfortable with LGPL/AGPL obligations for a private, self-hosted service. Get legal advice if you plan to distribute or host it for others.
3. **Engine vs custom.** Use NautilusTrader (faster to live trading, RC-stage v2) or build a thinner custom engine (more work, full control)?
4. **Language split.** Pure Python first (recommended), or start Rust for the feed handler and order path now?
5. **Tick volume and retention.** How many ticks per day, and how many years of history? This decides whether DuckDB/Parquet is enough or QuestDB is needed from the start.
6. **Data vendor.** Databento (adapter exists, paid per usage) vs broker-provided feed (Rithmic) vs CME direct? This affects historical bar quality and cost.
7. **Deployment target.** Is the production box Windows or Linux? If Windows, decide between native services (NSSM) or accepting Docker/WSL2 overhead.
8. **Latency budget.** What is the acceptable order-to-ack and signal-to-order latency? Without a number, you cannot justify Rust or a different bus.
9. **Message persistence and replay.** Do you need replay of market data for debugging and backtests from the bus itself (JetStream) or only from Parquet files?
10. **Risk controls ownership.** Pre-trade risk checks should be in the order path (Rust or Python), not only in the strategy. Decide where they live and who can override them.
11. **Broker API cost.** Monthly fees for Rithmic/Tradovate/NinjaTrader APIs and market data subscriptions for CME Micro products.
12. **Testing environment.** Use the broker's simulator or paper account before live. Decide on the paper-trading gate before going live.

---

## Sources

- NautilusTrader integrations docs: https://nautilustrader.io/docs/latest/integrations
- NautilusTrader adapters guide: https://nautilustrader.io/docs/latest/concepts/adapters/
- NautilusTrader v2 on PyPI (2.0.0rc2): https://pypi.org/project/nautilus_trader/2.0.0rc2/
- NautilusTrader licensing policy: https://nautilustrader.io/legal/open-source-licensing/
- nautilus-databento crate: https://docs.rs/crate/nautilus-databento/0.48.0/source/src/lib.rs
- PEP 779 (free-threaded Python supported): https://peps.python.org/pep-0779/
- QuestDB vs ClickHouse 2026 benchmark (vendor): https://questdb.com/blog/clickhouse-vs-questdb-comparison/
- TimescaleDB vs QuestDB 2026 benchmark (vendor): https://questdb.com/blog/timescaledb-vs-questdb-comparison/
- KX TSBS benchmark (vendor): https://kx.com/blog/benchmarking-kdb-x-vs-questdb-clickhouse-timescaledb-and-influxdb-with-tsbs/
- Rithmic R | Protocol via Ironbeam: https://www.ironbeam.com/rithmic-api-futures-trading/
- Rithmic API pricing via Amp: https://ampfutures.com/platforms/r-api
- rithmic-rs (unofficial Rust client): https://docs.rs/crate/rithmic-rs/0.7.0/source/README.md
- NATS Windows service docs: https://nats-io.github.io/docs/nats_server/windows_srv.html
- NATS install mirror (unofficial): https://mintlify.com/nats-io/nats-server/installation
- NATS vs Redpanda comparison (weak source): https://kubaik.github.io/compare-kafka-redpanda-nats-for-event-driven-systems/
- Interactive Brokers NinjaTrader 8 integration: https://www.interactivebrokers.com/docs/third-party-integrations/specific-third-party-connection-details/ninja-trader-8/introduction
- StockSharp Tradovate connector: https://doc.stocksharp.com/en/topics/api/connectors/stock_market/tradovate

Items to re-verify before a decision: Nautilus v2 version and release status, the exact license per crate, the official adapter list (Rithmic/Tradovate/NinjaTrader absence), Redpanda and Redis license terms, ArcticDB license, and any Rithmic micro-contract support.
