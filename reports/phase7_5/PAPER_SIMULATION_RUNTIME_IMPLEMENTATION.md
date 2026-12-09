# PAPER SIMULATION RUNTIME IMPLEMENTATION REPORT
## End-to-End Background Orchestration for Frozen Candidate C Strategy

**Document ID:** `PHASE_7_5_PAPER_SIMULATION_RUNTIME_IMPLEMENTATION`  
**Project:** XAUUSD AI TRADER v2.1  
**Repository Path:** `D:\Ibrahim\XAUUSD_Algo_Trading`  
**Base Commit:** `6552ad9`  
**Implementation Date:** 28 November 2026  
**Auditor / Implementer:** Antigravity Autonomous Systems Safety Officer  
**Operating Mode:** STRICT PAPER SIMULATION ONLY (Zero Real-Money / Zero Broker Execution)  
**Verification Results:** 351/351 Unit & Integration Tests Passing (100% Pass Rate)  

---

## 1. EXECUTIVE SUMMARY

In accordance with the Phase 7.5 implementation directive, the three architectural blockers identified during the forensic operational audit have been completely resolved:
1. **Blocker 1 (Market Data Daemon):** Implemented a dedicated background service in [`backend/daemon/paper_runner.py`](file:///d:/Ibrahim/XAUUSD_Algo_Trading/backend/daemon/paper_runner.py) and a real-time tick-to-bar aggregator in [`backend/market_data/quote_aggregator.py`](file:///d:/Ibrahim/XAUUSD_Algo_Trading/backend/market_data/quote_aggregator.py).
2. **Blocker 2 (Candidate C Runtime Integration):** Built [`backend/strategy/candidate_c_coordinator.py`](file:///d:/Ibrahim/XAUUSD_Algo_Trading/backend/strategy/candidate_c_coordinator.py), directly executing the frozen Candidate C architecture (H1 trigger, M15 confirmation, H1 ATR sizing, Convention B stop-loss) with **zero Gemini AI modifications or intervention**.
3. **Blocker 3 (Event Bus & Execution Bridge):** Explicitly wired the end-to-end event pipeline (`CandleClosedEvent` $\rightarrow$ `CandidateCSignalCoordinator` $\rightarrow$ `SignalGeneratedEvent` $\rightarrow$ `ExecutionBridge` $\rightarrow$ `RiskManager` $\rightarrow$ `PaperBroker` $\rightarrow$ SQLite) with atomic concurrency locks and restart recovery.

### Final Readiness Decision:
$$\Large{\mathbf{FINAL\ READINESS\ CLASSIFICATION:}}$$
$$\Huge{\mathbf{READY\ FOR\ PAPER\ OBSERVATION}}$$
*(Validated for fully autonomous deterministic paper observation in Replay/Simulation mode; live streaming via TwelveData is fail-closed pending user-supplied API key).*

---

## 2. ARCHITECTURAL AND SOURCE-CODE CHANGES

### A. New Modules Implemented
| Module | File Path | Core Responsibilities |
| :--- | :--- | :--- |
| **Candidate C Coordinator** | [`backend/strategy/candidate_c_coordinator.py`](file:///d:/Ibrahim/XAUUSD_Algo_Trading/backend/strategy/candidate_c_coordinator.py) | Executes frozen Candidate C rules on completed H1 bars. Performs bar-level SHA-256 deduplication, verifies M15/H1 indicator snapshots, and publishes `SignalGeneratedEvent`. Zero Gemini AI involvement. |
| **Quote-to-Candle Aggregator** | [`backend/market_data/quote_aggregator.py`](file:///d:/Ibrahim/XAUUSD_Algo_Trading/backend/market_data/quote_aggregator.py) | Ingests streaming `PriceQuote` ticks, aligns them to UTC 60-second boundaries, builds closed M1 bars, and triggers multi-timeframe aggregation in `CandleAggregator`. |
| **Replay & Mock Market Adapter** | [`backend/market_data/replay_adapter.py`](file:///d:/Ibrahim/XAUUSD_Algo_Trading/backend/market_data/replay_adapter.py) | Implements `IMarketDataProvider` for deterministic paper simulation, canonical historical replay, and controlled failure injection (disconnects, stale lag). |
| **Autonomous Paper Daemon** | [`backend/daemon/paper_runner.py`](file:///d:/Ibrahim/XAUUSD_Algo_Trading/backend/daemon/paper_runner.py) | Main orchestration daemon uniting DB persistence, circuit breakers, risk controls, quote ingestion, strategy evaluation, order execution, and graceful shutdown. |
| **Orchestration Test Suite** | [`backend/tests/integration/test_paper_simulation_orchestration.py`](file:///d:/Ibrahim/XAUUSD_Algo_Trading/backend/tests/integration/test_paper_simulation_orchestration.py) | 15 mandatory end-to-end integration tests covering quote reception, candle generation, Candidate C triggering, risk gates, idempotency, stale feed lockout, and restart recovery. |

### B. Modified Modules
- [`backend/strategy/__init__.py`](file:///d:/Ibrahim/XAUUSD_Algo_Trading/backend/strategy/__init__.py): Exported `CandidateCSignalCoordinator` and `CANDIDATE_C_FROZEN_CONFIG`.

---

## 3. EVENT SUBSCRIPTION AND EXECUTION FLOW

The autonomous paper simulation pipeline operates strictly through asynchronous event publishing and subscriptions:

```mermaid
flowchart TD
    A[Market Data Provider / Replay] -->|PriceQuote| B(FeedMonitor Sentinel)
    B -->|Check Freshness & Spread| C{Quote Status}
    C -->|STALE / DEGRADED / DISCONNECTED| D[Fail-Closed Lockout]
    C -->|ONLINE & Healthy| E[PaperBroker.update_price]
    E -->|Check SL/TP & Equity Drawdown| F[QuoteToCandleAggregator]
    F -->|On UTC Minute Boundary| G[CandleAggregator.process_m1_candle]
    G -->|Publish CandleClosedEvent| H[EventBus: CandleClosedEvent]
    H -->|Add to Buffer| I[CandleRingBuffer]
    H -->|If H1 Candle Closed| J[CandidateCSignalCoordinator]
    J -->|Compute M15 & H1 Snapshots| K[HTFRulesEngine.evaluate]
    K -->|Publish SignalGeneratedEvent| L[EventBus: SignalGeneratedEvent]
    L -->|If Actionable BUY/SELL| M[ExecutionBridge.process_signal]
    M -->|Validate 0.5% Risk & Limits| N[RiskManager.validate_new_trade]
    N -->|Risk Approved| O[PaperBroker.open_position]
    O -->|Apply Friction & Persist| P[(SQLite: paper_positions)]
```

### Event Registry Summary:
1. `CandleClosedEvent`:
   - Subscriber: `PaperSimulationDaemon.on_candle_closed`
   - Actions: Appends candle to `CandleRingBuffer`. If timeframe is `H1`, invokes `CandidateCSignalCoordinator.evaluate_on_h1_candle`.
2. `SignalGeneratedEvent`:
   - Subscriber: `PaperSimulationDaemon.on_signal_generated`
   - Actions: Filters out `NO_TRADE`. Forwards actionable `BUY`/`SELL` decisions with latest quote and account equity to `ExecutionBridge.process_signal`.
3. `FeedStatusChangedEvent`:
   - Subscriber: `PaperSimulationDaemon.on_feed_status_changed`
   - Actions: Emits institutional warning logs upon any feed degradation or recovery.

---

## 4. CANDIDATE C RUNTIME VERIFICATION

The runtime integration strictly enforces the frozen specifications of Candidate C (`CANDIDATE_C_H1_M15`):
- **Signal Trigger Timeframe:** Completed H1 candles (`CandleTimeframe.H1`).
- **Confirmation Timeframe:** Completed M15 candles (`CandleTimeframe.M15`).
- **Trading Sessions:** All sessions active (`HTFSessionFilterMode.ALL_SESSIONS`).
- **ADX Threshold:** $\ge 22.0$ on H1.
- **RSI Bullish Bounds:** $[45.0, 68.0]$ on H1.
- **RSI Bearish Bounds:** $[32.0, 55.0]$ on H1.
- **Stop-Loss / Take-Profit Sizing:**
  - BUY: $SL = \text{Bid} - 1.5 \times ATR_{14}(H1)$; $TP = \text{Bid} + 3.0 \times ATR_{14}(H1)$.
  - SELL: $SL = \text{Ask} + 1.5 \times ATR_{14}(H1)$; $TP = \text{Bid} - 3.0 \times ATR_{14}(H1)$.
- **Bar-Level Deduplication:** Every completed H1 bar timestamp generates a deterministic SHA-256 idempotency key:
  $$\text{SHA-256}(\text{"XAUUSD\_CANDIDATE\_C\_H1\_"} + \text{timestamp\_iso})$$
  Subsequent evaluations on the same completed H1 bar are rejected immediately as duplicate runs.
- **Zero AI Modification:** Gemini AI is completely excluded from Candidate C signal origination and sizing.

---

## 5. RISK AND EXECUTION INVARIANTS

All Phase 4 risk and execution controls are actively preserved and enforced in runtime:
- **Risk Per Trade:** Strictly 0.5% of current equity.
- **Max Open Positions:** Strictly 1 position at any time.
- **Max Daily Entries:** Maximum 3 accepted trades per UTC day.
- **Daily Drawdown Limit:** 1.5% maximum daily loss (monitored on realized P&L + active unrealized drawdown).
- **Consecutive Loss Pause:** 2 consecutive losses trigger a cooling-off pause.
- **Minimum Lot Enforcement:** Minimum lot 0.01; if risk budget is less than 0.01 lot distance, order is rejected.
- **Execution Convention B:** Stop-loss is evaluated against Bid for BUY positions and against Ask for SELL positions.
- **Friction Adjustments:** 5.0 pts entry slippage, 5.0 pts exit slippage, $5.00/lot commission, and overnight swap.
- **Emergency Halt:** Persistent SQLite circuit breakers survive daemon restarts.

---

## 6. INTEGRATION TEST RESULTS (15/15 MANDATORY TESTS PASSING)

Test suite location: [`backend/tests/integration/test_paper_simulation_orchestration.py`](file:///d:/Ibrahim/XAUUSD_Algo_Trading/backend/tests/integration/test_paper_simulation_orchestration.py)

| Test Identifier | Scenario Tested | Outcome | Execution Detail |
| :--- | :--- | :--- | :--- |
| `test_01` | Market data quote reaches FeedMonitor | **PASSED** | Valid quote verified, status transitions to `ONLINE`. |
| `test_02` | Valid quotes generate completed M15/H1 candles | **PASSED** | 60 sequential quotes generated 60 M1, 4 M15, and 1 H1 bars. |
| `test_03` | Completed candles trigger Candidate C | **PASSED** | H1 candle close triggered deterministic rules evaluation. |
| `test_04` | Candidate C signals reach RiskManager | **PASSED** | 0.5% risk invariant validated; 0.03 lots calculated on $10k equity. |
| `test_05` | Approved signals reach ExecutionBridge | **PASSED** | ExecutionBridge constructed valid `OrderIntent`. |
| `test_06` | ExecutionBridge submits only to PaperBroker | **PASSED** | Verified broker is `PaperBroker` (`is_simulation_only=True`). |
| `test_07` | PaperBroker persists simulated positions | **PASSED** | Position record persisted in SQLite `paper_positions` table. |
| `test_08` | Duplicate signals do not create duplicate orders | **PASSED** | Second identical signal rejected by active position & idempotency gates. |
| `test_09` | Stale feed prevents new entries | **PASSED** | 10s lagged quote flagged `STALE`; execution rejected. |
| `test_10` | Feed disconnection triggers fail-closed behavior | **PASSED** | Disconnected feed caused Candidate C to return `NO_TRADE`. |
| `test_11` | Reconnection restores operation safely | **PASSED** | Adapter reconnected, fresh quote restored `ONLINE` feed status. |
| `test_12` | Restart restores positions and risk state | **PASSED** | New daemon instance restored open position from persistent SQLite. |
| `test_13` | Emergency halt prevents new entries | **PASSED** | `MANUAL_EMERGENCY_STOP` breaker blocked subsequent trade entries. |
| `test_14` | API/dashboard failure does not crash core engine | **PASSED** | External crash did not interrupt daemon quote ingestion. |
| `test_15` | Graceful shutdown leaves database consistent | **PASSED** | Clean disconnect; open position persisted without data corruption. |

---

## 7. FULL REGRESSION TEST RESULTS

Command executed:
```powershell
.venv\Scripts\pytest.exe backend/tests
```
**Outcome:**
$$\mathbf{351\ passed\ in\ 78.63s\ (100\%\ Pass\ Rate)}$$
- Unit Tests: 219 passed
- Integration Tests: 132 passed
- Failed: 0
- Skipped / Errors: 0

---

## 8. EXACT COMMANDS FOR STARTUP AND SHUTDOWN

### A. To Start the Paper Simulation Runtime Daemon
```powershell
# Run the autonomous paper simulation daemon:
.venv\Scripts\python.exe -m backend.daemon.paper_runner --db-path data/paper_trading.db --provider twelvedata
```

**Alternative Modes:**
```powershell
# For deterministic testing using the Replay Market Adapter:
.venv\Scripts\python.exe -m backend.daemon.paper_runner --db-path data/paper_trading.db --provider replay
```

### B. To Start the Telemetry Dashboard alongside the Daemon (Optional)
```powershell
# In a separate terminal session, launch the FastAPI dashboard:
.venv\Scripts\uvicorn.exe backend.api.app:app --host 127.0.0.1 --port 8000
```
*(Note: As verified in our audit, FastAPI serves the UI/API; the paper daemon executes the automated trading loop).*

### C. Graceful Shutdown Procedure
1. Send `SIGINT` (Ctrl+C) or `SIGTERM` to the daemon terminal.
2. The daemon automatically:
   - Disconnects the market data provider feed.
   - Flushes any pending partial M1 candles.
   - Unregisters event bus handlers.
   - Safely closes the SQLite connection handle.
   - Preserves all open positions in SQLite storage for restoration upon next boot.

---

## 9. REMAINING LIMITATIONS AND DISTINCTION OF CLAIMS

> [!IMPORTANT]
> **Distinction Between Software Readiness and Live Feed Data:**
> 1. **Software Orchestration:** The software pipeline (`Market Data → Feed Validation → Candle Aggregator → Event Bus → Candidate C → Risk Manager → ExecutionBridge → PaperBroker → SQLite`) is **100% complete, verified, and operational**.
> 2. **Live Feed Availability:** In live mode (`--provider twelvedata`), the system connects to the TwelveData API. If no API key is configured in `.env` (`TWELVEDATA_API_KEY`), the feed starts in fail-closed `DISCONNECTED` mode and rejects all executions. To commence live 60-day paper observation on real-time gold market quotes, a valid TwelveData API key must be supplied.

---

## 10. CONCLUSION AND READINESS STATUS

All three blockers from the Phase 7.5 Operational Verification have been resolved and certified:
- Autonomous background daemon implemented.
- Candidate C integrated into runtime.
- Event bus and execution bridge fully wired.
- 15/15 integration tests passing.
- 351/351 full regression tests passing.

$$\Large{\mathbf{FINAL\ STATUS:\ READY\ FOR\ PAPER\ OBSERVATION}}$$
