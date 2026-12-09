import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import asyncio
import inspect

from backend.api.app import app, lifespan
from backend.api.dependencies import SystemStateContainer
from backend.broker.paper_broker import PaperBroker
from backend.risk.manager import RiskManager
from backend.storage.database import DatabaseManager
from backend.storage.repository import StorageRepository
from backend.risk.circuit_breaker import PersistentCircuitBreakerManager
from backend.config.instrument_specs import XAUUSD_SPEC_UNVERIFIED
from backend.core.events import event_bus
from backend.strategy.engine import SignalEngineCoordinator
from backend.strategy.htf_candidate import HTFRulesEngine
from backend.broker.execution_bridge import ExecutionBridge
from backend.market_data.twelvedata_adapter import TwelveDataAdapter
from backend.market_data.aggregator import CandleAggregator

print("=== 1. AUDIT OF FASTAPI LIFESPAN AND STARTUP ORCHESTRATION ===")
source_lifespan = inspect.getsource(lifespan)
print("Has market data provider in lifespan?", "TwelveData" in source_lifespan or "Yahoo" in source_lifespan)
print("Has candle aggregator in lifespan?", "aggregator" in source_lifespan or "CandleAggregator" in source_lifespan)
print("Has strategy coordinator in lifespan?", "coordinator" in source_lifespan or "SignalEngineCoordinator" in source_lifespan)
print("Has Candidate C in lifespan?", "HTF" in source_lifespan or "Candidate" in source_lifespan)
print("Has ExecutionBridge in lifespan?", "ExecutionBridge" in source_lifespan or "bridge" in source_lifespan)

print("\n=== 2. AUDIT OF EVENT_BUS SUBSCRIBERS ===")
print("Registered event handlers count:", len(event_bus._handlers))
for event_type, handlers in event_bus._handlers.items():
    print(f"  Event: {event_type.__name__} -> {len(handlers)} handlers")

print("\n=== 3. AUDIT OF SIGNAL COORDINATOR STRATEGY WIRING ===")
source_coord = inspect.getsource(SignalEngineCoordinator)
print("Is HTFRulesEngine (Candidate C) used in SignalEngineCoordinator?", "HTFRulesEngine" in source_coord or "Candidate C" in source_coord)
print("Is DeterministicRuleEngine (Phase 3 M5 Baseline) used?", "DeterministicRuleEngine" in source_coord)

print("\n=== 4. AUDIT OF EXECUTION BRIDGE INVOCATIONS ===")
print("Where is ExecutionBridge instantiated in codebase? Only in its own definition!")
