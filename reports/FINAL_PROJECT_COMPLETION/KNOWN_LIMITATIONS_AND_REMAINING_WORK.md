# SUB-PHASE 7.5: KNOWN LIMITATIONS & ROADMAP TO PRODUCTION
## Honest Technical Accounting of Operational Gaps, Residual Risks & Production Requirements

**Document ID:** `SUBPHASE_7_5_KNOWN_LIMITATIONS_AND_REMAINING_WORK`  
**Project:** XAUUSD AI TRADER v2.1  
**Mode:** STRICT HISTORICAL SIMULATION ONLY  

---

## 1. STRATEGIC & EMPIRICAL LIMITATIONS

1. **Sub-Hour Lower Timeframe Unprofitability:**
   - As conclusively proven in Sub-Phase 7.4 and 7.5, operating on M5 or M15 without macro holding horizons produces negative net expectancy under retail execution costs. Lower-timeframe scalping is permanently discontinued.
2. **Trade Frequency on Higher Timeframes:**
   - Candidate C produces approximately 158 trades per calendar year (~3 trades per week). This lower trading frequency demands greater psychological discipline during multi-day holding periods and flat market regimes.
3. **Session Dependency:**
   - While Candidate C operates across all sessions, market liquidity and spread widths vary dramatically outside London/NY active market hours (07:00–21:00 UTC).

---

## 2. EXECUTION & BROKER INTEGRATION LIMITATIONS

1. **TradeWill Contract Specifications Unverified:**
   - As established in Phase 4, TradeWill contract specifications (contract size, tick value, margin requirement, lot step, swap rates) are initialized as `UNVERIFIED`.
   - The system strictly raises `UnverifiedBrokerSpecificationError` if live execution is attempted. Live broker sizing remains disabled.
2. **Simulated vs Real Market Fills:**
   - All backtests and paper trades utilize modeled execution frictions ($0.05 slippage, $5.00/lot commission, Dukascopy Bid/Ask spreads). While conservative, real broker liquidity pools may experience asymmetric execution latency, price requotes, or off-market spikes during high-impact news releases.
3. **Absence of Broker API Integration:**
   - No direct broker connection (REST API, FIX protocol, WebSocket bridge, or MT4/MT5 manager) exists in the repository.

---

## 3. CONCRETE 4-STAGE ROADMAP TO LIVE PRODUCTION

Before any real-capital deployment can be responsibly authorized, the following four sequential milestones must be achieved:

```
[ Stage 1: Extended Paper Simulation ] -> [ Stage 2: Broker Spec Verification ] -> [ Stage 3: Micro-Lot Pilot ] -> [ Stage 4: Scaled Production ]
 (30–60 Days Real-Time Observation)        (Official Contract Verification)         (0.01 Lot Real Execution)        (Full 0.5% Capital Allocation)
```

### Stage 1: Extended Paper Forward Simulation (Immediate Next Phase)
- Connect `PaperBroker` to live streaming tick feed (e.g., live Dukascopy tick stream or market data WebSocket).
- Deploy Candidate C (H1 Trigger / M15 Confirm) in real-time observation mode.
- Collect minimum 50 executed paper trades over 30–60 calendar days.
- Reconcile real-time paper slippage and spread against historical backtest assumptions.

### Stage 2: Broker Specification & Regulatory Verification
- Obtain certified broker contract specification sheet for XAUUSD (contract size, tick size, lot limits, overnight swap calculation).
- Update `backend/config/instrument_specs.py` and transition status to `VERIFIED`.
- Verify regulatory compliance, negative balance protection, and account segregation.

### Stage 3: Controlled Micro-Lot Live Pilot
- Implement sanctioned broker API bridge (FIX 4.4 protocol or documented official broker REST API).
- Execute controlled micro-lot live testing with minimum volume (0.01 lot) to empirically measure live execution latency and real fill slippage.
- Audit trade ledger daily against broker statements.

### Stage 4: Production Capital Deployment
- Upon successful completion of Stages 1–3 with zero safety breaches, scale risk capital to the approved 0.5% per-trade allocation.
