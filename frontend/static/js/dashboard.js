/**
 * XAUUSD AI TRADER v2.1 — Master Dashboard UI Controller
 * 
 * INVARIANTS:
 * 1. Observational-only by default. Trading remains PAPER / HISTORICAL SIMULATION ONLY.
 * 2. Manual BUY/SELL permitted ONLY inside isolated PAPER SANDBOX mode after server preview.
 * 3. Candidate C Strategy displays deterministic backend engine output (Zero LLM).
 * 4. Raw negative quote latencies preserved (never clamped to zero).
 * 5. Never display fabricated or midpoint BID/ASK values when feed is DISCONNECTED.
 */

document.addEventListener('DOMContentLoaded', () => {
  // --- DOM Elements ---
  const el = {
    utcClock: document.getElementById('utc-clock'),
    wsStatusDot: document.getElementById('ws-status-dot'),
    wsStatusText: document.getElementById('ws-status-text'),
    feedStatusText: document.getElementById('feed-status-text'),
    feedLatencyText: document.getElementById('feed-latency-text'),
    systemStatusBadge: document.getElementById('system-status-badge'),
    hdrDaemonState: document.getElementById('hdr-daemon-state'),
    navObsProgress: document.getElementById('nav-obs-progress'),
    btnAuthKey: document.getElementById('btn-auth-key'),
    btnEmergencyHalt: document.getElementById('btn-emergency-halt'),

    // Market Bar
    marketProvenanceBadge: document.getElementById('market-provenance-badge'),
    bidPrice: document.getElementById('bid-price'),
    askPrice: document.getElementById('ask-price'),
    spreadPoints: document.getElementById('spread-points'),
    quoteFrequency: document.getElementById('quote-frequency'),
    quoteAgeRaw: document.getElementById('quote-age-raw'),
    quoteTimestamp: document.getElementById('quote-timestamp'),

    // Account & Risk
    startingBalance: document.getElementById('metric-starting-balance'),
    accountBalance: document.getElementById('metric-account-balance'),
    currentEquity: document.getElementById('metric-current-equity'),
    availableBalance: document.getElementById('metric-available-balance'),
    realizedPnl: document.getElementById('metric-realized-pnl'),
    unrealizedPnl: document.getElementById('metric-unrealized-pnl'),
    dailyPnl: document.getElementById('metric-daily-pnl'),
    dailyDrawdownPct: document.getElementById('metric-daily-dd-pct'),
    dailyDrawdownBar: document.getElementById('metric-daily-dd-bar'),
    dailyTradeCount: document.getElementById('metric-daily-trades'),
    consecutiveLosses: document.getElementById('metric-consecutive-losses'),
    accountPerf: document.getElementById('metric-account-perf'),

    // Candlestick Chart
    chartSourceBadge: document.getElementById('chart-source-badge'),
    chartSourceSelect: document.getElementById('chart-source-select'),
    chartOhlcReadout: document.getElementById('chart-ohlc-readout'),

    // Active Strategy & Indicators
    headerActiveStrategy: document.getElementById('header-active-strategy'),
    signalCardTitle: document.getElementById('signal-card-title'),
    strategyPanelTitle: document.getElementById('strategy-panel-title'),
    candidateSignalBadge: document.getElementById('signal-candidate-badge'),
    strategyPanelVerdict: document.getElementById('strategy-panel-verdict'),
    sigH1Brief: document.getElementById('sig-h1-brief'),
    sigM15Brief: document.getElementById('sig-m15-brief'),
    signalTime: document.getElementById('signal-time'),
    h1TrendText: document.getElementById('ind-h1-trend'),
    m15ConfirmText: document.getElementById('ind-m15-confirm'),
    h1WarmupText: document.getElementById('ind-h1-warmup'),
    rsi14Text: document.getElementById('ind-rsi-14'),
    adx14Text: document.getElementById('ind-adx-14'),
    macdText: document.getElementById('ind-macd'),
    h1AtrText: document.getElementById('ind-h1-atr'),
    atrSlTpText: document.getElementById('ind-atr-sltp'),
    strategyExplanation: document.getElementById('strategy-explanation'),
    strategyRuleList: document.getElementById('strategy-rule-list'),

    // Trade Preview & Sandbox
    previewDirection: document.getElementById('preview-direction'),
    previewSlInput: document.getElementById('preview-sl-input'),
    previewTpInput: document.getElementById('preview-tp-input'),
    btnRunPreview: document.getElementById('btn-run-preview'),
    previewValidationBadge: document.getElementById('preview-validation-badge'),
    prevEntry: document.getElementById('prev-entry'),
    prevLots: document.getElementById('prev-lots'),
    prevSl: document.getElementById('prev-sl'),
    prevRiskUsd: document.getElementById('prev-risk-usd'),
    prevTp: document.getElementById('prev-tp'),
    prevRiskPct: document.getElementById('prev-risk-pct'),
    prevSpread: document.getElementById('prev-spread'),
    prevStatusMsg: document.getElementById('prev-status-msg'),
    sandboxEquity: document.getElementById('sandbox-equity'),
    sandboxTradesToday: document.getElementById('sandbox-trades-today'),
    btnSandboxBuy: document.getElementById('btn-sandbox-buy'),
    btnSandboxSell: document.getElementById('btn-sandbox-sell'),
    sandboxGateReason: document.getElementById('sandbox-gate-reason'),

    // Active Positions
    activePositionBody: document.getElementById('active-position-body'),
    sandboxActivePositionBody: document.getElementById('sandbox-active-position-body'),
    btnClosePrimaryPos: document.getElementById('btn-close-primary-pos'),
    btnCloseSandboxPos: document.getElementById('btn-close-sandbox-pos'),

    // Trade History
    tradeHistoryBody: document.getElementById('trade-history-body'),
    sandboxHistoryBody: document.getElementById('sandbox-history-body'),
    tradeHistoryCount: document.getElementById('trade-history-count'),
    btnHistoryPrev: document.getElementById('btn-history-prev'),
    btnHistoryNext: document.getElementById('btn-history-next'),
    historyPageLabel: document.getElementById('history-page-label'),

    // Risk & Circuit Breakers
    riskFrozenRules: document.getElementById('risk-frozen-rules'),
    riskUtilizationBody: document.getElementById('risk-utilization-body'),
    riskRejectionsList: document.getElementById('risk-rejections-list'),
    breakerGrid: document.getElementById('breaker-grid'),

    // Analytics & Backtesting
    paperAnalyticsGrid: document.getElementById('paper-analytics-grid'),
    historicalBaselineBody: document.getElementById('historical-baseline-body'),
    decisionOutcomeBadge: document.getElementById('decision-outcome-badge'),
    decisionLiveGuardBadge: document.getElementById('decision-live-guard-badge'),
    obsLifecycleGrid: document.getElementById('obs-lifecycle-grid'),
    obsCampaignMonitorPanel: document.getElementById('obs-campaign-monitor-panel'),
    statEvalGrid: document.getElementById('stat-eval-grid'),
    decisionRecommendationsBox: document.getElementById('decision-recommendations-box'),
    decisionGatesBody: document.getElementById('decision-gates-body'),
    obsDailyAuditBody: document.getElementById('obs-daily-audit-body'),
    backtestModeStrategy: document.getElementById('tab-mode-strategy'),
    backtestModeSynthetic: document.getElementById('tab-mode-synthetic'),
    backtestDatasetSelect: document.getElementById('bt-dataset-select'),
    backtestCsvArea: document.getElementById('bt-csv-content'),
    backtestSyntheticCount: document.getElementById('bt-synthetic-count'),
    backtestOptTrainTest: document.getElementById('bt-opt-traintest'),
    backtestOptWalkForward: document.getElementById('bt-opt-walkforward'),
    backtestOptSensitivity: document.getElementById('bt-opt-sensitivity'),
    btnRunBacktest: document.getElementById('btn-run-backtest'),
    btnCancelBacktest: document.getElementById('btn-cancel-backtest'),
    backtestStatusPanel: document.getElementById('bt-status-panel'),
    backtestStatusBadge: document.getElementById('bt-status-badge'),
    backtestProgressBar: document.getElementById('bt-progress-bar'),
    backtestMessage: document.getElementById('bt-message'),
    backtestResultsCard: document.getElementById('bt-results-card'),
    btResultMetrics: document.getElementById('bt-result-metrics'),
    btResultWarnings: document.getElementById('bt-result-warnings'),
    btJsonViewer: document.getElementById('bt-json-viewer'),
    btnToggleJson: document.getElementById('btn-toggle-json'),

    // Health, Logs & Config
    healthOverallBadge: document.getElementById('health-overall-badge'),
    systemHealthGrid: document.getElementById('system-health-grid'),
    appLogLevelSelect: document.getElementById('app-log-level-select'),
    btnRefreshLogs: document.getElementById('btn-refresh-logs'),
    appLogBody: document.getElementById('app-log-body'),
    auditLogBody: document.getElementById('audit-log-body'),
    auditCategorySelect: document.getElementById('audit-category-select'),
    btnAuditPrev: document.getElementById('btn-audit-prev'),
    btnAuditNext: document.getElementById('btn-audit-next'),
    auditPageLabel: document.getElementById('audit-page-label'),
    configReadonlyGrid: document.getElementById('config-readonly-grid'),

    // Modals & Toast
    floatingToast: document.getElementById('floating-toast'),
    floatingToastText: document.getElementById('floating-toast-text'),
    modalHalt: document.getElementById('modal-halt'),
    modalReset: document.getElementById('modal-reset'),
    modalAuth: document.getElementById('modal-auth'),
    modalSandboxOrder: document.getElementById('modal-sandbox-order'),
    modalResult: document.getElementById('modal-result')
  };

  // --- Internal State ---
  let activePositionData = null;
  let sandboxPositionData = null;
  let lastValidMarket = null;
  let lastPreviewResult = null;
  let pendingSandboxDirection = null;
  let selectedChartTf = 'M15';
  let historyOffset = 0;
  const historyLimit = 15;
  let auditOffset = 0;
  const auditLimit = 15;
  let selectedBacktestMode = 'HISTORICAL_STRATEGY';
  let activeBacktestId = null;
  let backtestPollTimer = null;
  let targetResetBreakerType = null;
  let toastTimer = null;

  // --- Initialize Canvas Charts ---
  let equityChart = null;
  let drawdownChart = null;
  let paperEquityChart = null;
  let paperDrawdownChart = null;
  let candlestickChart = null;

  try {
    const eqCanvas = document.getElementById('chart-equity');
    if (eqCanvas) equityChart = new TerminalChart(eqCanvas);
    const ddCanvas = document.getElementById('chart-drawdown');
    if (ddCanvas) drawdownChart = new TerminalChart(ddCanvas);
    const peqCanvas = document.getElementById('chart-paper-equity');
    if (peqCanvas) paperEquityChart = new TerminalChart(peqCanvas);
    const pddCanvas = document.getElementById('chart-paper-drawdown');
    if (pddCanvas) paperDrawdownChart = new TerminalChart(pddCanvas);
    const candleCanvas = document.getElementById('chart-candlestick');
    if (candleCanvas) {
      candlestickChart = new CandlestickChart(candleCanvas, (bar) => {
        if (!el.chartOhlcReadout) return;
        if (!bar) {
          el.chartOhlcReadout.innerHTML = '<span>Hover chart for OHLCV inspection</span>';
          return;
        }
        const safeTs = escapeHtml(String(bar.timestamp_utc || '').replace('T', ' ').slice(0, 19) + ' UTC');
        el.chartOhlcReadout.innerHTML = `
          <span><strong>${safeTs}</strong></span>
          <span>O: <strong>${Number(bar.open).toFixed(2)}</strong></span>
          <span>H: <strong class="val-positive">${Number(bar.high).toFixed(2)}</strong></span>
          <span>L: <strong class="val-negative">${Number(bar.low).toFixed(2)}</strong></span>
          <span>C: <strong>${Number(bar.close).toFixed(2)}</strong></span>
          <span>V: ${Number(bar.volume || 0).toFixed(2)}</span>
        `;
      });
    }
  } catch (e) {
    console.warn('[Dashboard] Chart init error:', e);
  }

  // --- Safe HTML Sanitization Helper ---
  function escapeHtml(str) {
    if (str === null || str === undefined) return '';
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function formatDuration(openedIso) {
    if (!openedIso) return '--';
    const sec = Math.max(0, Math.floor((Date.now() - new Date(openedIso).getTime()) / 1000));
    const h = Math.floor(sec / 3600);
    const m = Math.floor((sec % 3600) / 60);
    const s = sec % 60;
    return `${h}h ${m}m ${s}s`;
  }

  function generateIdempotencyKey() {
    if (window.crypto && window.crypto.randomUUID) {
      return `sbx-${window.crypto.randomUUID()}`;
    }
    return `sbx-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
  }

  // --- Workspace Tabs ---
  function activateWorkspaceTab(targetId) {
    if (!targetId) return;
    const btn = document.querySelector(`.ws-tab-btn[data-tab="${targetId}"]`);
    const section = document.getElementById(targetId);
    if (!btn || !section) return;

    document.querySelectorAll('.ws-tab-btn').forEach(b => b.classList.remove('active'));
    document.querySelectorAll('.workspace-section').forEach(s => s.classList.remove('active'));
    btn.classList.add('active');
    section.classList.add('active');

    // Lazy refresh active view data
    if (targetId === 'tab-overview') {
      if (candlestickChart) candlestickChart.render();
    } else if (targetId === 'tab-history') {
      loadPositionHistory();
      loadSandboxState();
    } else if (targetId === 'tab-risk') {
      loadRiskStatus();
      loadCircuitBreakers();
    } else if (targetId === 'tab-analytics') {
      loadPaperAnalytics();
      loadHistoricalBaseline();
      loadObservationAndDecisionReport();
    } else if (targetId === 'tab-system') {
      loadSystemHealth();
      loadApplicationLogs();
      loadAuditLogs();
    } else if (targetId === 'tab-config') {
      loadReadonlyConfig();
    }
  }

  document.querySelectorAll('.ws-tab-btn').forEach(btn => {
    btn.addEventListener('click', () => activateWorkspaceTab(btn.getAttribute('data-tab')));
  });

  // --- 1. Real-Time UTC Clock ---
  function updateClock() {
    const now = new Date();
    const iso = now.toISOString().replace('T', ' ').substr(0, 19) + ' UTC';
    if (el.utcClock) el.utcClock.textContent = iso;
  }
  setInterval(updateClock, 1000);
  updateClock();

  // --- 2. In-Memory Auth Helpers ---
  function updateAuthIndicator() {
    if (el.btnAuthKey) {
      if (ApiClient.hasApiKey()) {
        el.btnAuthKey.innerHTML = '&#128274; Auth: Set (Memory)';
        el.btnAuthKey.classList.remove('btn-outline');
        el.btnAuthKey.classList.add('btn-primary');
      } else {
        el.btnAuthKey.innerHTML = '&#128273; Auth: Not Set';
        el.btnAuthKey.classList.remove('btn-primary');
        el.btnAuthKey.classList.add('btn-outline');
      }
    }
  }

  function promptApiKeyIfNeeded() {
    if (!ApiClient.hasApiKey()) {
      openModal(el.modalAuth);
      return false;
    }
    return true;
  }

  // --- 3. Telemetry WebSocket Setup ---
  const ws = new TelemetryWebSocket({
    onStatusChange: (status) => {
      if (!el.wsStatusDot || !el.wsStatusText) return;
      el.wsStatusDot.className = 'status-dot';
      if (status === 'CONNECTED') {
        el.wsStatusText.textContent = 'TELEMETRY: CONNECTED';
      } else if (status === 'RECONNECTING') {
        el.wsStatusDot.classList.add('stale');
        el.wsStatusText.textContent = 'TELEMETRY: RECONNECTING';
      } else if (status === 'STALE') {
        el.wsStatusDot.classList.add('stale');
        el.wsStatusText.textContent = 'TELEMETRY: STALE';
      } else {
        el.wsStatusDot.classList.add('disconnected');
        el.wsStatusText.textContent = `TELEMETRY: ${status}`;
      }
    },
    onEvent: (event) => handleTelemetryEvent(event)
  });
  ws.connect();

  function handleTelemetryEvent(ev) {
    if (!ev || !ev.event_type) return;
    switch (ev.event_type) {
      case 'HEARTBEAT':
        if (el.feedStatusText) el.feedStatusText.textContent = ev.feed_status || 'DISCONNECTED';
        break;
      case 'PRICE_TICK':
        applyMarketQuoteUpdate({
          data_available: true,
          bid: ev.bid,
          ask: ev.ask,
          spread_points: ev.spread_points,
          quote_age_ms: ev.feed_latency_ms,
          feed_status: ev.feed_status || 'ONLINE',
          provenance: ev.source || 'LIVE_STREAM',
          source_timestamp_utc: ev.provider_timestamp_utc || ev.timestamp_utc
        });
        break;
      case 'CANDLE_CLOSED':
        loadMarketCandles();
        loadStrategyStatus();
        break;
      case 'INDICATOR_UPDATE':
      case 'SIGNAL_EVALUATED':
        loadStrategyStatus();
        break;
      case 'POSITION_UPDATE':
        loadSystemState();
        loadAccountSummary();
        break;
      case 'TRADE_CLOSED':
        loadPositionHistory();
        loadSystemState();
        loadAccountSummary();
        break;
      case 'CIRCUIT_BREAKER_UPDATE':
        loadCircuitBreakers();
        loadRiskStatus();
        loadSystemState();
        break;
      case 'SYSTEM_ALERT':
        showFloatingAlert(ev.severity, ev.message);
        break;
      default:
        break;
    }
  }

  function applyMarketQuoteUpdate(snap) {
    const statusStr = snap.feed_status || 'DISCONNECTED';
    if (el.feedStatusText) el.feedStatusText.textContent = statusStr;

    if (!snap.data_available || snap.bid === null || snap.ask === null) {
      lastValidMarket = null;
      if (el.bidPrice) el.bidPrice.textContent = '--.--';
      if (el.askPrice) el.askPrice.textContent = '--.--';
      if (el.spreadPoints) el.spreadPoints.textContent = '-- pts';
      if (el.quoteFrequency) el.quoteFrequency.textContent = '-- Hz';
      if (el.quoteAgeRaw) el.quoteAgeRaw.textContent = '-- ms';
      if (el.feedLatencyText) el.feedLatencyText.textContent = '--ms';
      if (el.quoteTimestamp) el.quoteTimestamp.textContent = 'DATA UNAVAILABLE';
      if (el.marketProvenanceBadge) {
        el.marketProvenanceBadge.textContent = statusStr;
        el.marketProvenanceBadge.className = 'badge badge-danger';
      }
      if (candlestickChart) candlestickChart.setLiveQuote(null, null);
      return;
    }

    lastValidMarket = snap;
    if (el.bidPrice) el.bidPrice.textContent = Number(snap.bid).toFixed(2);
    if (el.askPrice) el.askPrice.textContent = Number(snap.ask).toFixed(2);
    if (el.spreadPoints) el.spreadPoints.textContent = `${Number(snap.spread_points).toFixed(1)} pts`;
    if (el.quoteFrequency) {
      if (snap.quote_frequency_hz !== undefined) {
        el.quoteFrequency.textContent = snap.quote_frequency_hz !== null
          ? `${Number(snap.quote_frequency_hz).toFixed(2)} Hz`
          : '-- Hz';
      }
    }
    // Preserve negative raw latency (do not clamp!)
    const rawAge = snap.quote_age_ms;
    if (el.quoteAgeRaw) el.quoteAgeRaw.textContent = rawAge !== null && rawAge !== undefined ? `${Number(rawAge).toFixed(1)} ms` : '-- ms';
    if (el.feedLatencyText) el.feedLatencyText.textContent = rawAge !== null && rawAge !== undefined ? `${Number(rawAge).toFixed(0)}ms` : '--ms';
    if (el.quoteTimestamp && snap.source_timestamp_utc) {
      el.quoteTimestamp.textContent = new Date(snap.source_timestamp_utc).toISOString().slice(11, 19) + 'Z';
    }
    if (el.marketProvenanceBadge) {
      el.marketProvenanceBadge.textContent = snap.provenance || statusStr;
      el.marketProvenanceBadge.className = 'badge ' + (statusStr === 'ONLINE' ? 'badge-success' : 'badge-warning');
    }

    if (candlestickChart) {
      candlestickChart.setLiveQuote(statusStr === 'ONLINE' ? snap.bid : null, statusStr === 'ONLINE' ? snap.ask : null);
    }

    recalcPositionRows(snap.bid, snap.ask);
  }

  function recalcPositionRows(bid, ask) {
    [
      { data: activePositionData, curId: 'active-pos-curprice', pnlId: 'active-pos-pnl' },
      { data: sandboxPositionData, curId: 'sbx-pos-curprice', pnlId: 'sbx-pos-pnl' }
    ].forEach(item => {
      if (!item.data) return;
      const isBuy = item.data.direction === 'BUY';
      const curPx = isBuy ? bid : ask;
      const diff = isBuy ? (curPx - item.data.entry_price) : (item.data.entry_price - curPx);
      const pnl = diff * item.data.lots * 100.0 - (item.data.commission || 0);
      const curEl = document.getElementById(item.curId);
      const pnlEl = document.getElementById(item.pnlId);
      if (curEl) curEl.textContent = curPx.toFixed(2);
      if (pnlEl) {
        pnlEl.textContent = `${pnl >= 0 ? '+' : ''}$${pnl.toFixed(2)}`;
        pnlEl.className = pnl >= 0 ? 'val-positive' : 'val-negative';
      }
    });
  }

  // --- 4. Load Core State & Account Summary ---
  async function loadSystemState() {
    try {
      const state = await ApiClient.getSystemState();
      if (el.systemStatusBadge) {
        const isHalted = state.status === 'HALTED' || state.circuit_breakers_tripped;
        el.systemStatusBadge.textContent = isHalted ? 'SYSTEM HALTED' : 'RUNNING (PAPER)';
        el.systemStatusBadge.className = 'badge ' + (isHalted ? 'badge-danger' : 'badge-success');
      }

      const d = state.daily_metrics || {};
      if (el.dailyTradeCount) {
        const trades = d.trades_count || 0;
        el.dailyTradeCount.textContent = `${trades} / 3`;
        el.dailyTradeCount.className = 'metric-value ' + (trades >= 3 ? 'val-negative' : trades === 2 ? 'val-warning' : '');
      }
      if (el.consecutiveLosses) {
        const losses = d.consecutive_losses || 0;
        el.consecutiveLosses.textContent = `${losses} / 2`;
        el.consecutiveLosses.className = 'metric-value ' + (losses >= 2 ? 'val-negative' : losses === 1 ? 'val-warning' : '');
      }

      if (state.has_open_position && state.active_position) {
        renderActivePosition(state.active_position);
      } else {
        renderNoActivePosition();
      }
    } catch (err) {
      console.warn('[Dashboard] Failed to fetch system state:', err.message);
    }
  }

  async function loadAccountSummary() {
    try {
      const acc = await ApiClient.getAccountSummary();
      if (el.startingBalance) el.startingBalance.textContent = `$${Number(acc.starting_capital || 10000).toLocaleString('en-US', { minimumFractionDigits: 2 })}`;
      if (el.accountBalance) el.accountBalance.textContent = `Settled: $${Number(acc.balance || 10000).toLocaleString('en-US', { minimumFractionDigits: 2 })}`;
      if (el.currentEquity) el.currentEquity.textContent = `$${Number(acc.equity || 10000).toLocaleString('en-US', { minimumFractionDigits: 2 })}`;
      if (el.availableBalance) el.availableBalance.textContent = `Available: $${Number(acc.available_balance || 10000).toLocaleString('en-US', { minimumFractionDigits: 2 })}`;

      const realPnl = Number(acc.realized_pnl || 0);
      if (el.realizedPnl) {
        el.realizedPnl.textContent = `${realPnl >= 0 ? '+' : ''}$${realPnl.toFixed(2)}`;
        el.realizedPnl.className = 'metric-value metric-lg ' + (realPnl >= 0 ? 'val-positive' : 'val-negative');
      }
      if (el.unrealizedPnl) {
        if (acc.unrealized_pnl === null && acc.has_open_position) {
          el.unrealizedPnl.textContent = 'Unrealized: UNAVAILABLE (Feed Offline)';
          el.unrealizedPnl.className = 'val-warning';
        } else {
          const u = Number(acc.unrealized_pnl || 0);
          el.unrealizedPnl.textContent = `Unrealized: ${u >= 0 ? '+' : ''}$${u.toFixed(2)}`;
          el.unrealizedPnl.className = u >= 0 ? 'val-positive' : 'val-negative';
        }
      }
      const dPnl = Number(acc.daily_pnl || 0);
      if (el.dailyPnl) {
        el.dailyPnl.textContent = `${dPnl >= 0 ? '+' : ''}$${dPnl.toFixed(2)}`;
        el.dailyPnl.className = 'metric-value ' + (dPnl >= 0 ? 'val-positive' : 'val-negative');
      }
      const ddPct = Number(acc.current_drawdown_pct || 0);
      if (el.dailyDrawdownPct) {
        el.dailyDrawdownPct.textContent = `${ddPct.toFixed(2)}% / 1.50%`;
        el.dailyDrawdownPct.className = 'metric-value metric-lg ' + (ddPct >= 1.5 ? 'val-negative' : ddPct >= 1.0 ? 'val-warning' : '');
      }
      if (el.dailyDrawdownBar) {
        el.dailyDrawdownBar.style.width = `${Math.min((ddPct / 1.5) * 100, 100)}%`;
        el.dailyDrawdownBar.className = 'progress-fill ' + (ddPct >= 1.5 ? 'danger' : ddPct >= 1.0 ? 'warning' : '');
      }
      if (el.accountPerf) {
        el.accountPerf.textContent = `${Number(acc.win_rate_pct || 0).toFixed(1)}% (${Number(acc.return_pct || 0).toFixed(2)}%)`;
      }
    } catch (err) {
      console.warn('[Dashboard] Failed to fetch account summary:', err.message);
    }
  }

  // --- 5. Live Market Snapshot, Candles & Candidate C Strategy ---
  async function loadMarketSnapshot() {
    try {
      const snap = await ApiClient.getMarketSnapshot();
      applyMarketQuoteUpdate(snap);
    } catch (err) {
      console.warn('[Dashboard] Market snapshot unavailable:', err.message);
    }
  }

  async function loadMarketCandles() {
    if (!candlestickChart) return;
    try {
      const src = el.chartSourceSelect ? el.chartSourceSelect.value : 'auto';
      const data = await ApiClient.getMarketCandles(selectedChartTf, 150, src);
      if (el.chartSourceBadge) {
        if (!data.data_available) {
          el.chartSourceBadge.textContent = 'DATA UNAVAILABLE';
          el.chartSourceBadge.className = 'badge badge-danger';
        } else if (data.is_live_data) {
          el.chartSourceBadge.textContent = `LIVE BUFFER (${data.count})`;
          el.chartSourceBadge.className = 'badge badge-success';
        } else {
          el.chartSourceBadge.textContent = `HISTORICAL SAMPLE (${escapeHtml(data.dataset_name || '')})`;
          el.chartSourceBadge.className = 'badge badge-warning';
        }
      }
      candlestickChart.setChartData({
        candles: data.candles || [],
        positionMarkers: data.position_markers,
        signalMarkers: data.signal_markers || []
      });
    } catch (err) {
      console.warn('[Dashboard] Failed to load chart candles:', err.message);
    }
  }

  document.querySelectorAll('.chart-tf-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.chart-tf-btn').forEach(b => b.classList.remove('active'));
      btn.classList.add('active');
      selectedChartTf = btn.getAttribute('data-tf') || 'M15';
      loadMarketCandles();
    });
  });

  if (el.chartSourceSelect) {
    el.chartSourceSelect.addEventListener('change', () => loadMarketCandles());
  }

  async function loadStrategyStatus() {
    try {
      const st = await ApiClient.getStrategyStatus();
      const verdict = st.status || 'WAIT';
      const badgeClass = verdict === 'BUY' ? 'badge-success' : verdict === 'SELL' ? 'badge-danger' : 'badge-neutral';
      const stratName = st.strategy_name || 'Candidate C';
      const isE4 = stratName === 'E4_PLUS_D1_EMA200' || stratName === 'C2_E4_TRAIL_25X';
      const tfLabel = isE4 ? 'H1/H4/D1' : `${st.signal_timeframe || 'H1'}/${st.confirmation_timeframe || 'M15'}`;

      if (el.headerActiveStrategy) el.headerActiveStrategy.textContent = `${stratName} (${tfLabel})`;
      if (el.signalCardTitle) el.signalCardTitle.textContent = `${stratName} Signal`;
      if (el.strategyPanelTitle) el.strategyPanelTitle.textContent = `\u{1F3AF} Screen D — ${stratName} Signal Engine`;

      if (el.candidateSignalBadge) {
        el.candidateSignalBadge.textContent = verdict;
        el.candidateSignalBadge.className = `badge ${badgeClass}`;
      }
      if (el.strategyPanelVerdict) {
        el.strategyPanelVerdict.textContent = verdict;
        el.strategyPanelVerdict.className = `badge ${badgeClass}`;
      }

      const h1 = st.h1_trigger || {};
      const m15 = st.m15_confirmation || {};
      if (el.sigH1Brief) el.sigH1Brief.textContent = h1.status || '--';
      if (el.sigM15Brief) el.sigM15Brief.textContent = m15.status || '--';
      if (el.signalTime) el.signalTime.textContent = st.signal_timestamp_utc ? new Date(st.signal_timestamp_utc).toISOString().slice(11, 19) + 'Z' : 'Awaiting H1 Close';

      if (el.h1TrendText) el.h1TrendText.textContent = `${h1.status || 'WARMING_UP'} (EMA200: ${h1.ema_200 ?? '--'})`;
      if (el.m15ConfirmText) {
        el.m15ConfirmText.textContent = isE4
          ? `${m15.status || 'WARMING_UP'}`
          : `${m15.status || 'WARMING_UP'} (EMA200: ${m15.ema_200 ?? '--'})`;
      }
      if (el.h1WarmupText) el.h1WarmupText.textContent = `${h1.bars_in_buffer ?? 0} / ${h1.warmup_required ?? 200}`;
      if (el.rsi14Text) el.rsi14Text.textContent = h1.rsi_14 ?? '--';
      if (el.adx14Text) el.adx14Text.textContent = h1.adx_14 ?? '--';
      if (el.macdText) el.macdText.textContent = h1.macd_hist ?? '--';
      if (el.h1AtrText) el.h1AtrText.textContent = h1.atr_14 ?? '--';
      if (el.atrSlTpText) {
        const trailMult = stratName === 'C2_E4_TRAIL_25X' ? '2.5x' : '2.0x';
        el.atrSlTpText.textContent = isE4
          ? `ATR ${h1.atr_14 ?? '--'} (SL 2.0x / 1R BE + ${trailMult} Trail)`
          : `ATR ${h1.atr_14 ?? '--'} (SL 1.5x / TP 3.0x)`;
      }
      if (el.strategyExplanation) el.strategyExplanation.textContent = st.explanation || 'Awaiting H1 candle completion.';

      if (el.strategyRuleList) {
        const rules = st.rule_outcomes || [];
        const rejections = st.rejection_reasons || [];
        if (rules.length > 0) {
          el.strategyRuleList.innerHTML = rules.map(r => `
            <div class="rule-item">
              <span>${escapeHtml(r.rule_name)}: <span style="color:var(--text-secondary)">${escapeHtml(r.detail)}</span></span>
              <span class="badge ${r.passed ? 'badge-success' : 'badge-danger'}">${r.passed ? 'PASS' : 'FAIL'}</span>
            </div>
          `).join('');
        } else if (rejections.length > 0) {
          el.strategyRuleList.innerHTML = rejections.map(rej => `
            <div class="rule-item">
              <span style="color:var(--color-amber)">${escapeHtml(rej)}</span>
              <span class="badge badge-warning">GATE</span>
            </div>
          `).join('');
        } else {
          el.strategyRuleList.innerHTML = `<div class="empty-state" style="padding:10px;">Awaiting H1 evaluation.</div>`;
        }
      }
    } catch (err) {
      console.warn('[Dashboard] Strategy status error:', err.message);
    }
  }

  // --- 6. Trade Preview & Paper Sandbox ---
  async function runTradePreview() {
    const dir = el.previewDirection ? el.previewDirection.value : 'BUY';
    const slVal = el.previewSlInput && el.previewSlInput.value ? parseFloat(el.previewSlInput.value) : null;
    const tpVal = el.previewTpInput && el.previewTpInput.value ? parseFloat(el.previewTpInput.value) : null;

    try {
      const res = await ApiClient.previewPaperTrade({
        direction: dir,
        sl_price: slVal,
        tp_price: tpVal,
        mode: 'PAPER_SANDBOX'
      });
      lastPreviewResult = res;

      if (el.previewValidationBadge) {
        el.previewValidationBadge.textContent = res.is_approved ? 'APPROVED' : 'REJECTED';
        el.previewValidationBadge.className = 'badge ' + (res.is_approved ? 'badge-success' : 'badge-danger');
      }
      if (el.prevEntry) el.prevEntry.textContent = res.entry_price !== null ? Number(res.entry_price).toFixed(2) : '--';
      if (el.prevSl) el.prevSl.textContent = res.sl_price !== null ? Number(res.sl_price).toFixed(2) : '--';
      if (el.prevTp) el.prevTp.textContent = res.tp_price !== null ? Number(res.tp_price).toFixed(2) : '--';
      if (el.prevLots) el.prevLots.textContent = res.position_size_lots !== null ? `${Number(res.position_size_lots).toFixed(2)} lots` : '-- lots';
      if (el.prevRiskUsd) el.prevRiskUsd.textContent = res.estimated_monetary_risk_usd !== null ? `$${Number(res.estimated_monetary_risk_usd).toFixed(2)}` : '--';
      if (el.prevRiskPct) el.prevRiskPct.textContent = res.risk_percentage !== null ? `${Number(res.risk_percentage).toFixed(3)}% / 0.50%` : '--% / 0.50%';
      if (el.prevSpread) el.prevSpread.textContent = res.spread_points !== null ? `${Number(res.spread_points).toFixed(1)} pts` : '-- pts';
      if (el.prevStatusMsg) {
        el.prevStatusMsg.textContent = res.message || '--';
        el.prevStatusMsg.className = 'metric-value ' + (res.is_approved ? 'val-positive' : 'val-negative');
      }

      updateSandboxOrderButtons(res);
    } catch (err) {
      showResultModal('Trade Preview Error', err.message, false);
    }
  }

  function updateSandboxOrderButtons(previewRes) {
    const canSubmit = Boolean(previewRes && previewRes.is_approved && previewRes.feed_status === 'ONLINE');
    if (el.btnSandboxBuy) el.btnSandboxBuy.disabled = !(canSubmit && previewRes.direction === 'BUY');
    if (el.btnSandboxSell) el.btnSandboxSell.disabled = !(canSubmit && previewRes.direction === 'SELL');
    if (el.sandboxGateReason) {
      el.sandboxGateReason.textContent = canSubmit
        ? `Ready for PAPER SANDBOX ${previewRes.direction} (${previewRes.position_size_lots} lots @ ${previewRes.entry_price}). Confirmation modal required.`
        : (previewRes ? previewRes.message : 'Run Trade Preview on live ONLINE feed to unlock PAPER SANDBOX submission.');
    }
  }

  if (el.btnRunPreview) {
    el.btnRunPreview.addEventListener('click', runTradePreview);
  }

  function openSandboxOrderModal(direction) {
    if (!lastPreviewResult || !lastPreviewResult.is_approved || lastPreviewResult.direction !== direction) {
      showResultModal('Preview Required', `Run an approved ${direction} preview first.`, false);
      return;
    }
    pendingSandboxDirection = direction;
    const summaryEl = document.getElementById('sandbox-order-summary');
    if (summaryEl) {
      summaryEl.innerHTML = `
        Direction: <strong>${escapeHtml(direction)}</strong><br>
        Entry: ${Number(lastPreviewResult.entry_price).toFixed(2)} | Size: ${Number(lastPreviewResult.position_size_lots).toFixed(2)} lots<br>
        SL: ${Number(lastPreviewResult.sl_price).toFixed(2)} | TP: ${Number(lastPreviewResult.tp_price).toFixed(2)}<br>
        Est. Risk: $${Number(lastPreviewResult.estimated_monetary_risk_usd).toFixed(2)} (${Number(lastPreviewResult.risk_percentage).toFixed(3)}%)
      `;
    }
    const keyInput = document.getElementById('sandbox-key-input');
    if (keyInput) keyInput.value = ApiClient.getApiKey() || '';
    const chk = document.getElementById('sandbox-confirm-check');
    if (chk) chk.checked = false;
    openModal(el.modalSandboxOrder);
  }

  if (el.btnSandboxBuy) el.btnSandboxBuy.addEventListener('click', () => openSandboxOrderModal('BUY'));
  if (el.btnSandboxSell) el.btnSandboxSell.addEventListener('click', () => openSandboxOrderModal('SELL'));

  const btnConfirmSandboxOrder = document.getElementById('btn-confirm-sandbox-order');
  if (btnConfirmSandboxOrder) {
    btnConfirmSandboxOrder.addEventListener('click', async () => {
      const chk = document.getElementById('sandbox-confirm-check');
      if (!chk || !chk.checked) {
        alert('Confirmation checkbox is required.');
        return;
      }
      const keyInput = document.getElementById('sandbox-key-input');
      if (keyInput && keyInput.value.trim()) {
        ApiClient.setApiKey(keyInput.value.trim());
        updateAuthIndicator();
      }
      if (!promptApiKeyIfNeeded()) return;

      try {
        btnConfirmSandboxOrder.disabled = true;
        const res = await ApiClient.submitSandboxOrder({
          direction: pendingSandboxDirection,
          sl_price: lastPreviewResult.sl_price,
          tp_price: lastPreviewResult.tp_price,
          idempotency_key: generateIdempotencyKey(),
          confirmed: true,
          mode: 'PAPER_SANDBOX'
        });
        closeModal(el.modalSandboxOrder);
        showResultModal('PAPER SANDBOX Order Filled', res.message, true);
        loadSandboxState();
      } catch (err) {
        showResultModal('PAPER SANDBOX Order Rejected', err.message, false);
      } finally {
        btnConfirmSandboxOrder.disabled = false;
      }
    });
  }

  async function loadSandboxState() {
    try {
      const sbx = await ApiClient.getSandboxState();
      if (!sbx.available) return;
      if (el.sandboxEquity) el.sandboxEquity.textContent = `$${Number(sbx.equity || 10000).toFixed(2)}`;
      if (el.sandboxTradesToday && sbx.daily_metrics) {
        el.sandboxTradesToday.textContent = `${sbx.daily_metrics.trades_count || 0} / 3`;
      }

      if (sbx.active_position) {
        renderSandboxActivePosition(sbx.active_position);
      } else {
        sandboxPositionData = null;
        if (el.btnCloseSandboxPos) el.btnCloseSandboxPos.style.display = 'none';
        if (el.sandboxActivePositionBody) {
          el.sandboxActivePositionBody.innerHTML = `<div class="empty-state">&#9875; No active PAPER SANDBOX positions.</div>`;
        }
      }

      if (el.sandboxHistoryBody) {
        const hist = sbx.closed_history || [];
        if (hist.length === 0) {
          el.sandboxHistoryBody.innerHTML = `<tr><td colspan="8" class="empty-state">No closed sandbox trades yet.</td></tr>`;
        } else {
          el.sandboxHistoryBody.innerHTML = hist.map(p => {
            const pnl = Number(p.realized_pnl || 0);
            return `
              <tr>
                <td><code>${escapeHtml(p.position_id)}</code></td>
                <td><span class="badge ${p.direction === 'BUY' ? 'badge-success' : 'badge-danger'}">${escapeHtml(p.direction)}</span></td>
                <td>${Number(p.lots).toFixed(2)}</td>
                <td>${Number(p.entry_price).toFixed(2)}</td>
                <td>${Number(p.exit_price || 0).toFixed(2)}</td>
                <td class="${pnl >= 0 ? 'val-positive' : 'val-negative'}">${pnl >= 0 ? '+' : ''}$${pnl.toFixed(2)}</td>
                <td><span class="badge badge-neutral">${escapeHtml(p.exit_reason || 'MANUAL')}</span></td>
                <td>${escapeHtml(p.closed_at_utc ? new Date(p.closed_at_utc).toLocaleTimeString() : '--')}</td>
              </tr>
            `;
          }).join('');
        }
      }
    } catch (err) {
      console.warn('[Dashboard] Failed to load sandbox state:', err.message);
    }
  }

  // --- 7. Active Positions (Primary & Sandbox) + Safe Manual Close ---
  function renderPositionTable(pos, curId, pnlId) {
    const isBuy = pos.direction === 'BUY';
    const entry = Number(pos.entry_price || 0).toFixed(2);
    const sl = pos.sl_price ? Number(pos.sl_price).toFixed(2) : '--';
    const tp = pos.tp_price ? Number(pos.tp_price).toFixed(2) : '--';
    const dur = formatDuration(pos.opened_at_utc);
    let curPxText = 'UNAVAILABLE';
    let pnlText = 'UNAVAILABLE';
    let pnlClass = 'val-warning';
    if (lastValidMarket && lastValidMarket.feed_status === 'ONLINE') {
      const evalPx = isBuy ? lastValidMarket.bid : lastValidMarket.ask;
      const diff = isBuy ? (evalPx - pos.entry_price) : (pos.entry_price - evalPx);
      const pnl = diff * pos.lots * 100.0 - (pos.commission || 0);
      curPxText = evalPx.toFixed(2);
      pnlText = `${pnl >= 0 ? '+' : ''}$${pnl.toFixed(2)}`;
      pnlClass = pnl >= 0 ? 'val-positive' : 'val-negative';
    }

    return `
      <div class="table-responsive">
        <table class="terminal-table">
          <thead>
            <tr>
              <th>ID</th>
              <th>Dir</th>
              <th>Lots</th>
              <th>Entry</th>
              <th>Eval (${isBuy ? 'BID' : 'ASK'})</th>
              <th>SL</th>
              <th>TP</th>
              <th>Floating P&amp;L</th>
              <th>Duration</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td><code>${escapeHtml(pos.position_id)}</code></td>
              <td><span class="badge ${isBuy ? 'badge-success' : 'badge-danger'}">${escapeHtml(pos.direction)}</span></td>
              <td>${Number(pos.lots).toFixed(2)}</td>
              <td>${entry}</td>
              <td id="${curId}">${curPxText}</td>
              <td class="val-negative">${sl}</td>
              <td class="val-positive">${tp}</td>
              <td id="${pnlId}" class="${pnlClass}">${pnlText}</td>
              <td>${escapeHtml(dur)}</td>
              <td><span class="badge badge-sim">${escapeHtml(pos.status || 'OPEN')}</span></td>
            </tr>
          </tbody>
        </table>
      </div>
    `;
  }

  function renderActivePosition(pos) {
    activePositionData = pos;
    if (el.btnClosePrimaryPos) el.btnClosePrimaryPos.style.display = 'inline-flex';
    if (el.activePositionBody) {
      el.activePositionBody.innerHTML = renderPositionTable(pos, 'active-pos-curprice', 'active-pos-pnl');
    }
  }

  function renderSandboxActivePosition(pos) {
    sandboxPositionData = pos;
    if (el.btnCloseSandboxPos) el.btnCloseSandboxPos.style.display = 'inline-flex';
    if (el.sandboxActivePositionBody) {
      el.sandboxActivePositionBody.innerHTML = renderPositionTable(pos, 'sbx-pos-curprice', 'sbx-pos-pnl');
    }
  }

  function renderNoActivePosition() {
    activePositionData = null;
    if (el.btnClosePrimaryPos) el.btnClosePrimaryPos.style.display = 'none';
    if (el.activePositionBody) {
      el.activePositionBody.innerHTML = `<div class="empty-state">&#9875; No active primary paper positions.</div>`;
    }
  }

  async function handleManualClose(targetMode) {
    if (!promptApiKeyIfNeeded()) return;
    if (!confirm(`Confirm closing active open position in ${targetMode} using PaperBroker?`)) return;
    try {
      const res = await ApiClient.closePaperPosition(targetMode, `Operator manual close (${targetMode})`);
      showResultModal('Position Closed', `Closed ${res.position_id} @ ${res.exit_price}\nRealized P&L: $${Number(res.realized_pnl).toFixed(2)}`, true);
      loadSystemState();
      loadAccountSummary();
      loadPositionHistory();
      loadSandboxState();
    } catch (err) {
      showResultModal('Close Position Failed', err.message, false);
    }
  }

  if (el.btnClosePrimaryPos) el.btnClosePrimaryPos.addEventListener('click', () => handleManualClose('PRIMARY_PAPER'));
  if (el.btnCloseSandboxPos) el.btnCloseSandboxPos.addEventListener('click', () => handleManualClose('PAPER_SANDBOX'));

  // --- 8. Historical Trade History ---
  async function loadPositionHistory() {
    try {
      const res = await ApiClient.getPositionHistory(historyLimit, historyOffset);
      if (el.tradeHistoryCount) el.tradeHistoryCount.textContent = `Total: ${res.total_count}`;
      if (!el.tradeHistoryBody) return;

      if (!res.positions || res.positions.length === 0) {
        el.tradeHistoryBody.innerHTML = `<tr><td colspan="11" class="empty-state">No closed primary paper trades recorded yet.</td></tr>`;
        return;
      }

      el.tradeHistoryBody.innerHTML = res.positions.map(p => {
        const netPnl = Number(p.realized_pnl || 0);
        const costs = Number((p.commission || 0) + Math.abs(p.swap || 0)).toFixed(2);
        const isBuy = p.direction === 'BUY';
        const openTime = p.opened_at_utc ? new Date(p.opened_at_utc).toLocaleTimeString() : '--';
        const exitTime = p.closed_at_utc ? new Date(p.closed_at_utc).toLocaleTimeString() : '--';
        return `
          <tr>
            <td><code>${escapeHtml(p.position_id)}</code></td>
            <td>${escapeHtml(openTime)}</td>
            <td>${escapeHtml(exitTime)}</td>
            <td><span class="badge ${isBuy ? 'badge-success' : 'badge-danger'}">${escapeHtml(p.direction)}</span></td>
            <td>${Number(p.lots).toFixed(2)}</td>
            <td>${Number(p.entry_price).toFixed(2)}</td>
            <td>${Number(p.exit_price || 0).toFixed(2)}</td>
            <td>${Number(p.sl_price).toFixed(2)} / ${Number(p.tp_price).toFixed(2)}</td>
            <td>$${costs} (${Number(p.spread_points || 0).toFixed(0)}pt)</td>
            <td class="${netPnl >= 0 ? 'val-positive' : 'val-negative'}">${netPnl >= 0 ? '+' : ''}$${netPnl.toFixed(2)}</td>
            <td><span class="badge badge-neutral">${escapeHtml(p.exit_reason || 'MANUAL')}</span></td>
          </tr>
        `;
      }).join('');

      if (el.historyPageLabel) {
        const page = Math.floor(historyOffset / historyLimit) + 1;
        const totalPages = Math.ceil(res.total_count / historyLimit) || 1;
        el.historyPageLabel.textContent = `Page ${page} of ${totalPages}`;
      }
      if (el.btnHistoryPrev) el.btnHistoryPrev.disabled = historyOffset === 0;
      if (el.btnHistoryNext) el.btnHistoryNext.disabled = (historyOffset + historyLimit) >= res.total_count;
    } catch (err) {
      console.warn('[Dashboard] Failed to load trade history:', err.message);
    }
  }

  if (el.btnHistoryPrev) el.btnHistoryPrev.addEventListener('click', () => { if (historyOffset >= historyLimit) { historyOffset -= historyLimit; loadPositionHistory(); } });
  if (el.btnHistoryNext) el.btnHistoryNext.addEventListener('click', () => { historyOffset += historyLimit; loadPositionHistory(); });

  // --- 9. Risk Management & Circuit Breakers ---
  async function loadRiskStatus() {
    try {
      const r = await ApiClient.getRiskStatus();
      const rules = r.frozen_rules || {};
      const util = r.utilization || {};

      if (el.riskFrozenRules) {
        el.riskFrozenRules.innerHTML = `
          <div class="metric-row"><span class="metric-label">Max Risk Per Trade:</span><span class="metric-value">${rules.max_risk_per_trade_pct}%</span></div>
          <div class="metric-row"><span class="metric-label">Daily Loss Limit:</span><span class="metric-value">${rules.max_daily_loss_pct}%</span></div>
          <div class="metric-row"><span class="metric-label">Max Daily Trades:</span><span class="metric-value">${rules.max_daily_trades} / day</span></div>
          <div class="metric-row"><span class="metric-label">Consecutive Loss Pause:</span><span class="metric-value">${rules.max_consecutive_losses} losses</span></div>
          <div class="metric-row"><span class="metric-label">Max Open Positions:</span><span class="metric-value">${rules.max_open_positions}</span></div>
          <div class="metric-row"><span class="metric-label">Spread Gate / Stale Gate:</span><span class="metric-value">${rules.max_allowed_spread_points} pts / ${rules.feed_stale_threshold_ms} ms</span></div>
          <div class="metric-row"><span class="metric-label">Execution Convention:</span><span class="metric-value" style="font-size:11px;">${escapeHtml(rules.buy_execution)} | ${escapeHtml(rules.sell_execution)}</span></div>
        `;
      }

      if (el.riskUtilizationBody) {
        el.riskUtilizationBody.innerHTML = `
          <div class="metric-row"><span class="metric-label">Daily Trades Used:</span><span class="metric-value">${util.daily_trades_used} / ${util.daily_trades_limit}</span></div>
          <div class="metric-row"><span class="metric-label">Consecutive Losses:</span><span class="metric-value">${util.consecutive_losses} / ${util.consecutive_losses_limit}</span></div>
          <div class="metric-row"><span class="metric-label">Daily Drawdown:</span><span class="metric-value">${util.daily_drawdown_pct}% / ${util.daily_drawdown_limit_pct}%</span></div>
          <div class="metric-row"><span class="metric-label">Open Positions:</span><span class="metric-value">${util.open_positions} / ${util.open_positions_limit}</span></div>
          <div class="metric-row"><span class="metric-label">Live Spread vs Gate:</span><span class="metric-value">${util.current_spread_points !== null ? util.current_spread_points + ' pts' : 'UNAVAILABLE'} / ${util.spread_gate_limit_points} pts</span></div>
        `;
      }

      if (el.riskRejectionsList) {
        const rej = r.recent_rejections || [];
        if (rej.length === 0) {
          el.riskRejectionsList.innerHTML = `<div class="empty-state" style="padding:10px;">No recent risk or strategy rejections.</div>`;
        } else {
          el.riskRejectionsList.innerHTML = rej.map(item => `
            <div class="rule-item">
              <span><strong>${escapeHtml(item.source)}:</strong> ${escapeHtml((item.reasons || []).join('; '))}</span>
              <span style="font-size:10px; color:var(--text-muted);">${escapeHtml((item.timestamp_utc || '').slice(11, 19))}</span>
            </div>
          `).join('');
        }
      }
    } catch (err) {
      console.warn('[Dashboard] Failed to load risk status:', err.message);
    }
  }

  async function loadCircuitBreakers() {
    try {
      const res = await ApiClient.getCircuitBreakers();
      if (!el.breakerGrid) return;
      const breakers = res.circuit_breakers || {};
      const resettableKeys = ['MANUAL_EMERGENCY_STOP', 'CONSECUTIVE_LOSS_LIMIT'];

      el.breakerGrid.innerHTML = Object.keys(breakers).map(key => {
        const b = breakers[key];
        const isTripped = b.is_tripped;
        const isResettable = resettableKeys.includes(key);
        const safeKey = escapeHtml(key);
        const safeReason = escapeHtml(b.trip_reason || b.reason || (isTripped ? 'Breaker active' : 'Normal operating limits enforced'));

        return `
          <div class="breaker-card ${isTripped ? 'tripped' : ''}">
            <div class="breaker-header">
              <span class="breaker-name">${safeKey}</span>
              <span class="badge ${isTripped ? 'badge-danger' : 'badge-success'}">${isTripped ? 'TRIPPED' : 'HEALTHY'}</span>
            </div>
            <div class="breaker-desc">${safeReason}</div>
            <div style="display: flex; justify-content: space-between; align-items: center; margin-top: 4px;">
              <span style="font-size: 10px; color: var(--text-muted);">
                ${isResettable ? '&#9881; Operator Resettable' : '&#128274; Invariant (Automatic)'}
              </span>
              ${isTripped && isResettable ? `<button class="btn btn-outline btn-sm btn-reset-breaker" data-breaker="${safeKey}">Reset</button>` : ''}
            </div>
          </div>
        `;
      }).join('');

      document.querySelectorAll('.btn-reset-breaker').forEach(btn => {
        btn.addEventListener('click', (e) => openResetModal(e.target.getAttribute('data-breaker')));
      });
    } catch (err) {
      console.warn('[Dashboard] Failed to load circuit breakers:', err.message);
    }
  }

  // --- 10. Paper Analytics & Historical Baseline ---
  async function loadPaperAnalytics() {
    try {
      const res = await ApiClient.getPaperAnalytics();
      const rep = res.report || {};
      if (el.paperAnalyticsGrid) {
        const lm = rep.long_metrics || {};
        const sm = rep.short_metrics || {};
        el.paperAnalyticsGrid.innerHTML = `
          <div class="metric-row"><span class="metric-label">Total Closed Trades:</span><span class="metric-value">${rep.closed_trades || 0}</span></div>
          <div class="metric-row"><span class="metric-label">Win Rate:</span><span class="metric-value">${Number(rep.win_rate_pct || 0).toFixed(1)}%</span></div>
          <div class="metric-row"><span class="metric-label">Profit Factor:</span><span class="metric-value">${Number(rep.profit_factor || 0).toFixed(2)}</span></div>
          <div class="metric-row"><span class="metric-label">Expectancy / Trade:</span><span class="metric-value">$${Number(rep.expectancy_per_trade || 0).toFixed(2)}</span></div>
          <div class="metric-row"><span class="metric-label">Avg Win / Avg Loss:</span><span class="metric-value val-positive">$${Number(rep.average_win || 0).toFixed(2)} / -$${Number(rep.average_loss || 0).toFixed(2)}</span></div>
          <div class="metric-row"><span class="metric-label">Max Drawdown:</span><span class="metric-value val-negative">${Number(rep.max_drawdown_pct || 0).toFixed(2)}% ($${Number(rep.max_drawdown_usd || 0).toFixed(2)})</span></div>
          <div class="metric-row"><span class="metric-label">BUY Performance:</span><span class="metric-value">${lm.trade_count || 0} trades ($${Number(lm.net_pnl || 0).toFixed(2)})</span></div>
          <div class="metric-row"><span class="metric-label">SELL Performance:</span><span class="metric-value">${sm.trade_count || 0} trades ($${Number(sm.net_pnl || 0).toFixed(2)})</span></div>
        `;
      }
      const curve = res.equity_curve || [];
      if (paperEquityChart) paperEquityChart.setData(curve.map(pt => pt.equity), 'equity');
      if (paperDrawdownChart) paperDrawdownChart.setData(curve.map(pt => pt.drawdown_pct), 'drawdown');
    } catch (err) {
      console.warn('[Dashboard] Failed to load paper analytics:', err.message);
    }
  }

  async function loadHistoricalBaseline() {
    try {
      const hb = await ApiClient.getHistoricalBaseline();
      if (!el.historicalBaselineBody) return;
      if (!hb.available || (!hb.candidate_c_summary && !hb.e4_d1_ema200_summary && !hb.phase_c_winner_summary)) {
        el.historicalBaselineBody.innerHTML = `<div class="empty-state">Historical benchmark archive not present on disk.</div>`;
        return;
      }
      const c = hb.candidate_c_summary;
      const e4 = hb.e4_d1_ema200_summary;
      const e4Oos = e4 && e4.oos_2026_r1 ? e4.oos_2026_r1 : null;
      const e4Block = e4 ? `
        <div class="grid-cols-4" style="margin-bottom:10px;">
          <div class="metric-row"><span class="metric-label">Active Edge:</span><span class="metric-value val-positive">${escapeHtml(e4.variant_id || 'E4_PLUS_D1_EMA200')}</span></div>
          <div class="metric-row"><span class="metric-label">2017–2025 (380 trades):</span><span class="metric-value val-positive">+$${Number(e4.total_net_pnl_17_25 || 0).toFixed(2)} (2x: +$${Number(e4.total_net_pnl_2_0x || 0).toFixed(2)})</span></div>
          <div class="metric-row"><span class="metric-label">2026 Untouched OOS:</span><span class="metric-value val-positive">${e4Oos ? `+$${Number(e4Oos.net_pnl).toFixed(2)} | NPF ${Number(e4Oos.npf).toFixed(2)} | WR ${Number(e4Oos.win_rate_pct).toFixed(1)}%` : 'N/A'}</span></div>
          <div class="metric-row"><span class="metric-label">DSR (k=1 / k=5):</span><span class="metric-value">${Number(e4.dsr_k1 || 0).toFixed(3)} / ${Number(e4.dsr_k5 || 0).toFixed(3)}</span></div>
        </div>
      ` : '';
      const pc = hb.phase_c_winner_summary;
      const pcComb = pc && pc.combined ? pc.combined : null;
      const pcMtc = pc && pc.multiple_testing ? pc.multiple_testing : null;
      const pcOos = pc && pc.oos_2026 ? pc.oos_2026 : null;
      const pcBlock = pcComb ? `
        <div class="grid-cols-4" style="margin-bottom:10px;">
          <div class="metric-row"><span class="metric-label">Promoted Phase C Edge:</span><span class="metric-value val-positive">${escapeHtml(pc.variant_id || 'C2_E4_TRAIL_25X')}</span></div>
          <div class="metric-row"><span class="metric-label">2017–2025 (${pcComb.trades || 0} trades):</span><span class="metric-value val-positive">+$${Number(pcComb.net_pnl || 0).toFixed(2)} (2x: +$${Number(pc.friction_2_0x_net_pnl || 0).toFixed(2)})</span></div>
          <div class="metric-row"><span class="metric-label">2026 Untouched OOS:</span><span class="metric-value val-positive">${pcOos ? `+$${Number(pcOos.net_pnl_1x).toFixed(2)} | NPF ${Number(pcOos.npf_1x).toFixed(2)} | DD ${Number(pcOos.max_dd_pct_1x).toFixed(2)}%` : 'N/A'}</span></div>
          <div class="metric-row"><span class="metric-label">DSR (k=6) / BH-FDR q:</span><span class="metric-value val-positive">${Number(pcMtc && pcMtc.deflated_sharpe_ratio || 0).toFixed(3)} / ${Number(pcMtc && pcMtc.bh_fdr_q_value || 0).toFixed(4)}</span></div>
        </div>
      ` : '';
      const candBlock = c ? `
        <div class="grid-cols-4">
          <div class="metric-row"><span class="metric-label">Legacy Baseline (NO-GO):</span><span class="metric-value">${escapeHtml(c.candidate_id)}</span></div>
          <div class="metric-row"><span class="metric-label">Trades:</span><span class="metric-value">${c.trades}</span></div>
          <div class="metric-row"><span class="metric-label">Net P&amp;L (2024–2025):</span><span class="metric-value val-positive">+$${Number(c.net_pnl_usd).toFixed(2)}</span></div>
          <div class="metric-row"><span class="metric-label">Profit Factor / WR / DD:</span><span class="metric-value">${Number(c.net_profit_factor).toFixed(2)} / ${Number(c.win_rate_pct).toFixed(1)}% / ${Number(c.max_drawdown_pct).toFixed(2)}%</span></div>
        </div>
      ` : '';
      el.historicalBaselineBody.innerHTML = `
        <div class="alert-banner info">${escapeHtml(hb.note)}</div>
        ${pcBlock}
        ${e4Block}
        ${candBlock}
      `;
    } catch (err) {
      console.warn('[Dashboard] Historical baseline load error:', err.message);
    }
  }

  async function loadObservationAndDecisionReport() {
    try {
      const [obsRes, decRes] = await Promise.all([
        ApiClient.getObservationSummary(90),
        ApiClient.getDecisionReport()
      ]);

      const lc = obsRes.lifecycle || {};
      const tp = obsRes.today_progress || {};
      const proj = obsRes.campaign_projection || {};
      const dec = decRes.decision_report || {};
      const st = decRes.statistical_evaluation || {};

      if (el.obsCampaignMonitorPanel) {
        const validDays = Number(proj.valid_days ?? lc.valid_observation_days ?? 0);
        const targetDays = Number(proj.target_valid_days ?? lc.target_valid_days ?? 60);
        const pctTotal = Math.min(100, Math.max(0, Number(proj.progress_percentage ?? lc.progress_percentage ?? 0)));
        const etaDate = proj.estimated_completion_date_utc || '--';
        const ext = proj.external_daemon;
        const extAlive = ext && (ext.pid_alive || ext.heartbeat_healthy);
        const extLabel = ext
          ? (ext.pid_alive
              ? `DAEMON ALIVE (PID ${ext.pid})`
              : (ext.heartbeat_healthy ? `DAEMON RUNNING (HEARTBEAT FRESH)` : `DAEMON ${escapeHtml(ext.daemon_status || 'OFFLINE')}`))
          : '';
        const extStatusHtml = ext
          ? `<span class="badge ${extAlive ? 'badge-success' : 'badge-warning'}">${extLabel}</span>`
            + (ext.last_valid_bid && ext.last_valid_ask ? ` <span style="font-family:var(--font-mono); font-size:11px;">Bid/Ask: <strong>${Number(ext.last_valid_bid).toFixed(2)} / ${Number(ext.last_valid_ask).toFixed(2)}</strong> (${Number(ext.last_spread_points || 0).toFixed(1)} pts)</span>` : '')
            + (ext.snapshot_age_seconds !== null && ext.snapshot_age_seconds !== undefined ? ` <span style="font-size:11px; color:var(--text-secondary);">Snapshot ${Number(ext.snapshot_age_seconds).toFixed(1)}s ago</span>` : '')
          : `<span class="badge badge-neutral">IN-PROCESS / NO EXTERNAL SNAPSHOT</span>`;

        const qObj = tp.valid_quotes || { count: 0, required: 5000, met: false, pct: 0 };
        const m1Obj = tp.m1_candles || { count: 0, required: 1200, met: false, pct: 0 };
        const h1Obj = tp.h1_candles || { count: 0, required: 20, met: false, pct: 0 };
        const reas = (tp.rejection_reasons || []).join(', ') || 'NONE';

        const meterCard = (title, obj, unit) => `
          <div class="terminal-card" style="padding:8px;">
            <div style="display:flex; justify-content:space-between; font-size:11px; margin-bottom:4px;">
              <span style="color:var(--text-secondary);">${escapeHtml(title)}</span>
              <span class="badge ${obj.met ? 'badge-success' : 'badge-warning'}">${obj.met ? 'MET' : `${Number(obj.pct || 0).toFixed(1)}%`}</span>
            </div>
            <div style="font-family:var(--font-mono); font-size:12px; font-weight:700; margin-bottom:5px;">
              ${Number(obj.count || 0).toLocaleString()} / ${Number(obj.required || 0).toLocaleString()} ${escapeHtml(unit)}
            </div>
            <div class="progress-track"><div class="progress-fill" style="width:${Math.min(100, Number(obj.pct || 0))}%; background:${obj.met ? 'var(--color-green)' : 'var(--color-amber)'};"></div></div>
          </div>
        `;

        el.obsCampaignMonitorPanel.innerHTML = `
          <div class="terminal-card" style="padding:10px; background:var(--bg-secondary);">
            <div style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:8px; margin-bottom:6px;">
              <div style="font-size:12px; font-weight:700;">
                60-Day Campaign Pace: <span style="color:var(--color-green);">${validDays} / ${targetDays}</span> Valid Days (${pctTotal.toFixed(1)}%)
                <span style="font-weight:400; color:var(--text-secondary); margin-left:8px;">Remaining: ${proj.remaining_valid_days ?? Math.max(0, targetDays - validDays)}d | Projected ETA: <strong>${escapeHtml(etaDate)}</strong></span>
              </div>
              <div style="display:flex; gap:8px; align-items:center; flex-wrap:wrap;">${extStatusHtml}</div>
            </div>
            <div class="progress-track" style="margin-bottom:10px;"><div class="progress-fill" style="width:${pctTotal}%; background:var(--color-blue);"></div></div>
            <div style="font-size:11px; font-weight:700; color:var(--text-secondary); margin-bottom:6px;">
              DAY ${tp.observation_day_index ?? 0} LIVE QUALIFICATION CHECKLIST (${escapeHtml(tp.calendar_date_utc || '--')}) &mdash; Status: ${escapeHtml(tp.status || 'N/A')} | Source: <code>${escapeHtml(tp.data_source || 'NONE')}</code>
            </div>
            <div class="grid-cols-4">
              ${meterCard('Valid Quotes Threshold', qObj, '')}
              ${meterCard('M1 Candles Threshold', m1Obj, 'bars')}
              ${meterCard('H1 Candles Threshold', h1Obj, 'bars')}
              <div class="terminal-card" style="padding:8px;">
                <div style="display:flex; justify-content:space-between; font-size:11px; margin-bottom:4px;">
                  <span style="color:var(--text-secondary);">Feed, Errors &amp; Spread</span>
                  <span class="badge ${tp.errors_zero_met && tp.feed_status === 'ONLINE' ? 'badge-success' : 'badge-warning'}">${escapeHtml(tp.feed_status || 'UNKNOWN')}</span>
                </div>
                <div style="font-family:var(--font-mono); font-size:11px;">
                  Err: <strong>${tp.system_errors_count ?? 0}</strong> | Spread: <strong>${Number(tp.avg_spread_points || 0).toFixed(1)} / ${Number(tp.max_spread_points || 0).toFixed(1)} pts</strong>
                </div>
                <div style="font-size:10px; color:var(--text-secondary); margin-top:4px; word-break:break-word;">
                  H1Eval: ${tp.signals_generated ?? 0} | Trades: ${tp.accepted_trades ?? 0} | State: <code>${escapeHtml(reas)}</code>
                </div>
              </div>
            </div>
          </div>
        `;
      }

      if (el.decisionOutcomeBadge) {
        const out = dec.outcome || 'CONDITIONAL_GO';
        el.decisionOutcomeBadge.textContent = out;
        el.decisionOutcomeBadge.className = 'badge ' + (
          out === 'GO' ? 'badge-success' : out === 'NO_GO' ? 'badge-danger' : 'badge-warning'
        );
      }
      if (el.decisionLiveGuardBadge) {
        const prohibited = dec.is_live_trading_prohibited !== false;
        el.decisionLiveGuardBadge.textContent = prohibited ? 'LIVE EXECUTION PROHIBITED' : 'EVALUATION COMPLETE';
        el.decisionLiveGuardBadge.className = 'badge ' + (prohibited ? 'badge-danger' : 'badge-success');
      }

      if (el.obsLifecycleGrid) {
        el.obsLifecycleGrid.innerHTML = `
          <div class="metric-row"><span class="metric-label">Valid Observation Days:</span><span class="metric-value">${lc.valid_observation_days ?? 0} / ${lc.target_valid_days ?? 60} (${Number(lc.progress_percentage || 0).toFixed(1)}%)</span></div>
          <div class="metric-row"><span class="metric-label">Campaign Status:</span><span class="metric-value">${escapeHtml(lc.lifecycle_status || 'PREPARATION_ONLY')}</span></div>
          <div class="metric-row"><span class="metric-label">Calendar Days Elapsed:</span><span class="metric-value">${lc.calendar_days_elapsed ?? 0}</span></div>
          <div class="metric-row"><span class="metric-label">Feed Unavailable / Closed:</span><span class="metric-value">${lc.feed_unavailable_days ?? 0} / ${lc.market_closed_days ?? 0}</span></div>
          <div class="metric-row"><span class="metric-label">Incomplete / Failure Days:</span><span class="metric-value">${lc.incomplete_days ?? 0} / ${lc.system_failure_days ?? 0}</span></div>
          <div class="metric-row"><span class="metric-label">Official Trades / PnL:</span><span class="metric-value">${lc.total_accepted_trades ?? 0} ($${Number(lc.total_realized_pnl || 0).toFixed(2)})</span></div>
          <div class="metric-row"><span class="metric-label">Active Breakers:</span><span class="metric-value">${lc.active_circuit_breakers_count ?? 0}</span></div>
          <div class="metric-row"><span class="metric-label">Ready for Evaluation:</span><span class="metric-value">${lc.is_ready_for_evaluation ? 'YES' : 'NO'}</span></div>
        `;
      }

      if (el.statEvalGrid) {
        const s15 = (st.sensitivity_scenarios || []).find(s => Number(s.friction_multiplier) === 1.5);
        const s20 = (st.sensitivity_scenarios || []).find(s => Number(s.friction_multiplier) === 2.0);
        el.statEvalGrid.innerHTML = `
          <div class="metric-row"><span class="metric-label">Sample Size (N):</span><span class="metric-value">${st.sample_size ?? 0} (${escapeHtml(st.sample_size_classification || 'NO_DATA')})</span></div>
          <div class="metric-row"><span class="metric-label">Mean / 95% CI:</span><span class="metric-value">$${Number(st.mean_trade_pnl || 0).toFixed(2)} [$${Number(st.ci_95_lower || 0).toFixed(2)}, $${Number(st.ci_95_upper || 0).toFixed(2)}]</span></div>
          <div class="metric-row"><span class="metric-label">Skew / Kurtosis:</span><span class="metric-value">${Number(st.skewness || 0).toFixed(2)} / ${Number(st.kurtosis || 0).toFixed(2)}</span></div>
          <div class="metric-row"><span class="metric-label">Stress 1.5x / 2.0x PnL:</span><span class="metric-value">${s15 ? '$' + Number(s15.adjusted_net_pnl).toFixed(2) : '--'} / ${s20 ? '$' + Number(s20.adjusted_net_pnl).toFixed(2) : '--'}</span></div>
        `;
      }

      if (el.decisionRecommendationsBox) {
        const recs = (dec.actionable_recommendations || []).map(r => `<li>${escapeHtml(r)}</li>`).join('');
        const warnHtml = st.statistical_validity_warning
          ? `<div class="alert-banner warning" style="margin-top:6px;">${escapeHtml(st.statistical_validity_warning)}</div>`
          : '';
        el.decisionRecommendationsBox.innerHTML = `
          <div class="alert-banner info">${escapeHtml(dec.executive_justification || '')}</div>
          ${warnHtml}
          ${recs ? `<ul style="margin:6px 0 0 18px; font-size:11px; color:var(--text-secondary);">${recs}</ul>` : ''}
        `;
      }

      if (el.decisionGatesBody) {
        const gates = dec.gates || [];
        if (gates.length === 0) {
          el.decisionGatesBody.innerHTML = `<tr><td colspan="5" class="empty-state">No decision gates evaluated.</td></tr>`;
        } else {
          el.decisionGatesBody.innerHTML = gates.map(g => {
            const cls = g.is_passed ? 'badge-success' : (g.severity_on_failure === 'FATAL' ? 'badge-danger' : 'badge-warning');
            const lbl = g.is_passed ? 'PASSED' : (g.severity_on_failure === 'FATAL' ? 'FAILED' : 'PENDING');
            return `
              <tr>
                <td><code>${escapeHtml(g.gate_id)}</code></td>
                <td>${escapeHtml(g.gate_name)}</td>
                <td>${escapeHtml(g.observed_value)}</td>
                <td>${escapeHtml(g.required_threshold)}</td>
                <td><span class="badge ${cls}">${lbl}</span></td>
              </tr>
            `;
          }).join('');
        }
      }

      if (el.obsDailyAuditBody) {
        const rows = obsRes.daily_records || [];
        if (rows.length === 0) {
          el.obsDailyAuditBody.innerHTML = `<tr><td colspan="12" class="empty-state">No daily observation audit rows recorded yet.</td></tr>`;
        } else {
          el.obsDailyAuditBody.innerHTML = rows.map(r => {
            const stCls = r.status === 'VALID_OBSERVATION_DAY' ? 'badge-success' :
              (r.status === 'SYSTEM_FAILURE_DAY' || r.status === 'FEED_UNAVAILABLE_DAY') ? 'badge-danger' : 'badge-warning';
            const pnl = Number(r.realized_pnl || 0);
            const ddPct = Number(r.daily_drawdown_pct || 0);
            const avgSp = Number(r.avg_spread_points || 0).toFixed(1);
            const maxSp = Number(r.max_spread_points || 0).toFixed(1);
            const reasList = (r.rejection_reasons || []).join(', ');
            const noteText = reasList ? `${r.notes || ''} [${reasList}]` : (r.notes || '');
            return `
              <tr>
                <td>${escapeHtml(r.calendar_date_utc)}</td>
                <td>${r.observation_day_index}</td>
                <td><span class="badge ${stCls}">${escapeHtml(r.status)}</span></td>
                <td>${escapeHtml(r.feed_status)}</td>
                <td><code>${escapeHtml(r.data_source)}</code></td>
                <td><span class="badge ${r.is_valid_for_60d_goal ? 'badge-success' : 'badge-neutral'}">${r.is_valid_for_60d_goal ? 'YES' : 'NO'}</span></td>
                <td>${Number(r.valid_quotes_count || 0).toLocaleString()}</td>
                <td>${r.m1_candles_count} / ${r.m15_candles_count} / ${r.h1_candles_count}</td>
                <td>${r.signals_generated} / ${r.accepted_trades}</td>
                <td class="${pnl >= 0 ? 'val-positive' : 'val-negative'}">${pnl >= 0 ? '+' : ''}$${pnl.toFixed(2)} (${ddPct.toFixed(2)}%)</td>
                <td>${avgSp} / ${maxSp} pts</td>
                <td style="font-size:10px; max-width:260px; word-break:break-word;">${escapeHtml(noteText)}</td>
              </tr>
            `;
          }).join('');
        }
      }
    } catch (err) {
      console.warn('[Dashboard] Observation & decision report load error:', err.message);
    }
  }

  // --- 11. System Health, Logs & Config ---
  async function loadSystemHealth() {
    try {
      const h = await ApiClient.getSystemHealth();
      const obs = h.observation_status || { valid_days: 0, target_days: 60 };
      const obsDayNum = obs.latest_day_index || 1;
      const obsDayStatus = obs.latest_status || obs.day1_status || 'N/A';
      if (el.navObsProgress) el.navObsProgress.textContent = `${obs.valid_days} / ${obs.target_days} (Day${obsDayNum}: ${obsDayStatus})`;
      if (el.hdrDaemonState) el.hdrDaemonState.textContent = h.daemon_status || 'STANDALONE';
      if (el.healthOverallBadge) {
        el.healthOverallBadge.textContent = `${h.api_health} | DB: ${h.database_health}`;
        el.healthOverallBadge.className = 'badge ' + (h.database_health === 'CONNECTED' ? 'badge-success' : 'badge-danger');
      }

      if (el.systemHealthGrid) {
        const res = h.resource_usage || {};
        const lastSnap = h.last_recorded_telemetry_snapshot;
        el.systemHealthGrid.innerHTML = `
          <div class="terminal-card" style="padding:10px;">
            <div class="metric-row"><span class="metric-label">Daemon Status:</span><span class="metric-value">${escapeHtml(h.daemon_status)}</span></div>
            <div class="metric-row"><span class="metric-label">Provider / Provenance:</span><span class="metric-value">${escapeHtml(h.provider_name)} (${escapeHtml(h.provenance || 'NONE')})</span></div>
            <div class="metric-row"><span class="metric-label">Feed Status / WS:</span><span class="metric-value">${escapeHtml(h.feed_status)} (${h.ws_telemetry_subscribers} clients)</span></div>
            <div class="metric-row"><span class="metric-label">Reconnects / Drops:</span><span class="metric-value">${h.reconnect_count} / ${h.disconnect_count}</span></div>
          </div>
          <div class="terminal-card" style="padding:10px;">
            <div class="metric-row"><span class="metric-label">Database Health:</span><span class="metric-value">${escapeHtml(h.database_health)}</span></div>
            <div class="metric-row"><span class="metric-label">Last Quote UTC:</span><span class="metric-value">${escapeHtml(h.last_successful_quote_utc || 'NONE')}</span></div>
            <div class="metric-row"><span class="metric-label">Raw Quote Age:</span><span class="metric-value">${h.quote_age_ms !== null ? h.quote_age_ms + ' ms' : 'UNAVAILABLE'}</span></div>
            <div class="metric-row"><span class="metric-label">Lock / Recovery:</span><span class="metric-value">${h.stale_lock_detected ? 'STALE LOCK ON DISK' : 'CLEAN'}</span></div>
          </div>
          <div class="terminal-card" style="padding:10px;">
            <div class="metric-row"><span class="metric-label">API Uptime:</span><span class="metric-value">${h.api_uptime_seconds}s</span></div>
            <div class="metric-row"><span class="metric-label">Memory / CPU Time:</span><span class="metric-value">${res.memory_mb ?? '--'} MB / ${res.cpu_seconds ?? '--'}s</span></div>
            <div class="metric-row"><span class="metric-label">Observation Counter:</span><span class="metric-value">${obs.valid_days} / ${obs.target_days}</span></div>
            <div class="metric-row"><span class="metric-label">Last Error:</span><span class="metric-value">${escapeHtml(h.last_error || 'None')}</span></div>
          </div>
          ${lastSnap ? `
            <div class="terminal-card" style="grid-column: 1 / -1; padding:10px;">
              <div style="font-size:11px; font-weight:700; color:var(--text-secondary);">${h.provider_name === 'mt5_readonly' || lastSnap.observation_runtime ? 'LIVE RUNTIME TELEMETRY SNAPSHOT' : 'HISTORICAL SIFTINGIO TEST FILE SNAPSHOT'} (${escapeHtml(lastSnap.observation_runtime?.data_source || lastSnap.feed_provider || 'data/sifting_24h_telemetry.json')})</div>
              <div style="font-family:var(--font-mono); font-size:11px; color:var(--text-primary);">
                Status: ${escapeHtml(lastSnap.daemon_status || 'N/A')} | Elapsed: ${lastSnap.elapsed_seconds}s | Valid Quotes: ${lastSnap.observation_runtime?.valid_quotes_count ?? lastSnap.provider_telemetry?.valid_quotes_count ?? 0} | M1/H1: ${lastSnap.observation_runtime?.m1_candles_count ?? lastSnap.m1_candles_accumulated ?? 0}/${lastSnap.observation_runtime?.h1_candles_count ?? '--'} | Spread: ${lastSnap.feed_monitor_telemetry?.last_spread_points ?? '--'} pts | Quote Age: ${lastSnap.feed_monitor_telemetry?.last_quote_age_ms ?? lastSnap.provider_telemetry?.latency_ms?.avg ?? '--'} ms
              </div>
            </div>
          ` : ''}
        `;
      }
    } catch (err) {
      console.warn('[Dashboard] System health load error:', err.message);
    }
  }

  async function loadApplicationLogs() {
    try {
      const lvl = el.appLogLevelSelect ? el.appLogLevelSelect.value : 'ALL';
      const res = await ApiClient.getApplicationLogs(100, lvl);
      if (!el.appLogBody) return;
      const logs = res.application_logs || [];
      if (logs.length === 0) {
        el.appLogBody.innerHTML = `<tr><td colspan="4" class="empty-state">No application logs match level filter.</td></tr>`;
        return;
      }
      el.appLogBody.innerHTML = logs.map(l => {
        const sevClass = l.level === 'ERROR' || l.level === 'CRITICAL' ? 'badge-danger' : l.level === 'WARNING' ? 'badge-warning' : 'badge-neutral';
        return `
          <tr>
            <td>${escapeHtml(new Date(l.timestamp_utc).toISOString().slice(11, 19) + 'Z')}</td>
            <td><span class="badge ${sevClass}">${escapeHtml(l.level)}</span></td>
            <td>${escapeHtml(l.module)}</td>
            <td style="word-break:break-word;">${escapeHtml(l.message)}</td>
          </tr>
        `;
      }).join('');
    } catch (err) {
      console.warn('[Dashboard] Failed to load app logs:', err.message);
    }
  }

  if (el.appLogLevelSelect) el.appLogLevelSelect.addEventListener('change', loadApplicationLogs);
  if (el.btnRefreshLogs) el.btnRefreshLogs.addEventListener('click', loadApplicationLogs);

  async function loadAuditLogs() {
    try {
      const cat = el.auditCategorySelect ? el.auditCategorySelect.value : null;
      const res = await ApiClient.getAuditLogs(auditLimit, auditOffset, cat === 'ALL' ? null : cat);
      if (!el.auditLogBody) return;
      if (!res.events || res.events.length === 0) {
        el.auditLogBody.innerHTML = `<tr><td colspan="5" class="empty-state">No audit logs match current filters.</td></tr>`;
        return;
      }
      el.auditLogBody.innerHTML = res.events.map(ev => {
        const time = escapeHtml(new Date(ev.timestamp_utc).toISOString().slice(11, 19) + 'Z');
        const catStr = escapeHtml(ev.category || '');
        const action = escapeHtml(ev.action || '');
        const sevClass = ev.severity === 'CRITICAL' ? 'badge-danger' : ev.severity === 'WARNING' ? 'badge-warning' : 'badge-neutral';
        const sev = escapeHtml(ev.severity || '');
        const detailsStr = typeof ev.details === 'object' ? JSON.stringify(ev.details) : String(ev.details || '');
        return `
          <tr>
            <td>${time}</td>
            <td><span class="badge badge-neutral">${catStr}</span></td>
            <td><strong>${action}</strong></td>
            <td><span class="badge ${sevClass}">${sev}</span></td>
            <td style="font-size: 11px; max-width: 400px; word-break: break-all;">${escapeHtml(detailsStr)}</td>
          </tr>
        `;
      }).join('');

      if (el.auditPageLabel) el.auditPageLabel.textContent = `Page ${Math.floor(auditOffset / auditLimit) + 1}`;
      if (el.btnAuditPrev) el.btnAuditPrev.disabled = auditOffset === 0;
      if (el.btnAuditNext) el.btnAuditNext.disabled = res.events.length < auditLimit;
    } catch (err) {
      console.warn('[Dashboard] Failed to load audit logs:', err.message);
    }
  }

  if (el.auditCategorySelect) el.auditCategorySelect.addEventListener('change', () => { auditOffset = 0; loadAuditLogs(); });
  if (el.btnAuditPrev) el.btnAuditPrev.addEventListener('click', () => { if (auditOffset >= auditLimit) { auditOffset -= auditLimit; loadAuditLogs(); } });
  if (el.btnAuditNext) el.btnAuditNext.addEventListener('click', () => { auditOffset += auditLimit; loadAuditLogs(); });

  async function loadReadonlyConfig() {
    try {
      const cfg = await ApiClient.getReadonlyConfig();
      if (!el.configReadonlyGrid) return;
      const creds = cfg.credentials_status || {};
      const cand = cfg.candidate_c_frozen || {};
      const e4 = cfg.e4_d1_ema200_frozen || {};
      const activeStrat = cfg.active_strategy || cand.variant || 'CANDIDATE_C_H1_M15';
      const isE4 = activeStrat === 'E4_PLUS_D1_EMA200' || activeStrat === 'C2_E4_TRAIL_25X';
      const rt = cfg.runtime || {};
      const sim = cfg.simulation_assumptions || {};
      el.configReadonlyGrid.innerHTML = `
        <div class="terminal-card" style="padding:12px;">
          <div class="card-header"><span class="card-title">Runtime &amp; Secret Presence (Masked)</span></div>
          <div class="metric-row"><span class="metric-label">Binding:</span><span class="metric-value">${escapeHtml(cfg.binding)}</span></div>
          <div class="metric-row"><span class="metric-label">Active Strategy:</span><span class="metric-value">${escapeHtml(activeStrat)}</span></div>
          <div class="metric-row"><span class="metric-label">Active Broker:</span><span class="metric-value">${escapeHtml(rt.active_broker)} (External Live: DISABLED)</span></div>
          <div class="metric-row"><span class="metric-label">Primary DB:</span><span class="metric-value">${escapeHtml(rt.primary_db_path)}</span></div>
          <div class="metric-row"><span class="metric-label">Sandbox DB:</span><span class="metric-value">${escapeHtml(rt.sandbox_db_path)}</span></div>
          <div class="metric-row"><span class="metric-label">SIFTING_API_KEY:</span><span class="badge ${creds.SIFTING_API_KEY === 'CONFIGURED' ? 'badge-success' : 'badge-neutral'}">${escapeHtml(creds.SIFTING_API_KEY)}</span></div>
          <div class="metric-row"><span class="metric-label">DASHBOARD_API_KEY:</span><span class="badge badge-neutral">${escapeHtml(creds.DASHBOARD_API_KEY)}</span></div>
        </div>
        <div class="terminal-card" style="padding:12px;">
          <div class="card-header"><span class="card-title">${isE4 ? `Active ${escapeHtml(activeStrat)} &amp; Assumptions` : 'Frozen Candidate C &amp; Assumptions'}</span></div>
          <div class="metric-row"><span class="metric-label">Variant:</span><span class="metric-value">${escapeHtml(isE4 ? e4.variant : cand.variant)}</span></div>
          <div class="metric-row"><span class="metric-label">Timeframes:</span><span class="metric-value">${escapeHtml(isE4 ? `${e4.signal_timeframe} trigger / ${e4.confirmation_timeframe} confirm` : `${cand.signal_timeframe} trigger / ${cand.confirmation_timeframe} confirm`)}</span></div>
          <div class="metric-row"><span class="metric-label">${isE4 ? 'SL / Trail / Mode:' : 'SL / TP / Spread Gate:'}</span><span class="metric-value">${isE4 ? `${e4.sl_atr_mult}x SL / ${e4.trail_atr_mult}x Trail | ${escapeHtml(e4.exit_mode)}` : `${cand.atr_sl_multiplier}x / ${cand.atr_tp_multiplier}x ATR | ${cand.max_allowed_spread_points} pts`}</span></div>
          <div class="metric-row"><span class="metric-label">AI Intervention:</span><span class="metric-value">${escapeHtml(isE4 ? e4.ai_intervention : cand.ai_intervention)}</span></div>
          <div class="metric-row"><span class="metric-label">Sim Friction (${escapeHtml(sim.label)}):</span><span class="metric-value">${sim.spread_points}pt / ${sim.slippage_points}pt / $${sim.commission_per_lot}</span></div>
        </div>
      `;
    } catch (err) {
      console.warn('[Dashboard] Config load error:', err.message);
    }
  }

  // --- 12. Backtesting Centre ---
  async function loadAvailableDatasets() {
    try {
      const res = await ApiClient.getAvailableDatasets();
      if (!el.backtestDatasetSelect) return;
      if (!res.datasets || res.datasets.length === 0) {
        el.backtestDatasetSelect.innerHTML = `<option value="">No preloaded CSVs found in data/historical</option>`;
        return;
      }
      el.backtestDatasetSelect.innerHTML = res.datasets.map(d => {
        const safeFilename = escapeHtml(d.filename || '');
        const safeSize = Number(d.size_kb || 0).toFixed(0);
        return `<option value="${safeFilename}">${safeFilename} (${safeSize} KB)</option>`;
      }).join('');
    } catch (err) {
      console.warn('[Dashboard] Failed to list datasets:', err.message);
    }
  }

  if (el.backtestModeStrategy && el.backtestModeSynthetic) {
    el.backtestModeStrategy.addEventListener('click', () => {
      selectedBacktestMode = 'HISTORICAL_STRATEGY';
      el.backtestModeStrategy.classList.add('active');
      el.backtestModeSynthetic.classList.remove('active');
    });
    el.backtestModeSynthetic.addEventListener('click', () => {
      selectedBacktestMode = 'SYNTHETIC_ACCOUNTING';
      el.backtestModeSynthetic.classList.add('active');
      el.backtestModeStrategy.classList.remove('active');
    });
  }

  if (el.btnRunBacktest) {
    el.btnRunBacktest.addEventListener('click', async () => {
      if (!promptApiKeyIfNeeded()) return;
      const payload = {
        mode: selectedBacktestMode,
        initial_equity: 10000.0,
        risk_per_trade_pct: 0.5,
        max_daily_loss_pct: 1.5,
        require_h1_warmup: selectedBacktestMode === 'HISTORICAL_STRATEGY',
        include_train_test_split: el.backtestOptTrainTest ? el.backtestOptTrainTest.checked : false,
        include_walk_forward: el.backtestOptWalkForward ? el.backtestOptWalkForward.checked : false,
        include_sensitivity: el.backtestOptSensitivity ? el.backtestOptSensitivity.checked : false,
        wait: false
      };

      const selectedDs = el.backtestDatasetSelect ? el.backtestDatasetSelect.value : '';
      const customCsv = el.backtestCsvArea ? el.backtestCsvArea.value.trim() : '';
      const synthCount = el.backtestSyntheticCount ? parseInt(el.backtestSyntheticCount.value, 10) : 0;

      if (customCsv) payload.csv_content = customCsv;
      else if (selectedDs) payload.dataset_path = selectedDs;
      else if (synthCount > 0) payload.synthetic_candles_count = synthCount;
      else payload.synthetic_candles_count = 500;

      try {
        el.btnRunBacktest.disabled = true;
        const res = await ApiClient.runBacktest(payload);
        activeBacktestId = res.backtest_id;
        if (el.backtestStatusPanel) el.backtestStatusPanel.style.display = 'block';
        if (el.backtestStatusBadge) { el.backtestStatusBadge.textContent = res.status; el.backtestStatusBadge.className = 'badge badge-warning'; }
        if (el.backtestMessage) el.backtestMessage.textContent = res.message || 'Queued execution';
        if (el.btnCancelBacktest) {
          el.btnCancelBacktest.disabled = false;
          el.btnCancelBacktest.style.display = 'inline-flex';
        }
        startBacktestPolling(activeBacktestId);
      } catch (err) {
        el.btnRunBacktest.disabled = false;
        showResultModal('Backtest Submission Failed', err.message, false);
      }
    });
  }

  if (el.btnCancelBacktest) {
    el.btnCancelBacktest.addEventListener('click', async () => {
      if (!activeBacktestId) return;
      if (!promptApiKeyIfNeeded()) return;
      const targetId = activeBacktestId;
      try {
        el.btnCancelBacktest.disabled = true;
        const res = await ApiClient.cancelBacktest(targetId, 'Backtest cancelled by operator from dashboard.');
        if (backtestPollTimer) {
          clearInterval(backtestPollTimer);
          backtestPollTimer = null;
        }
        activeBacktestId = null;
        if (el.backtestStatusBadge) {
          el.backtestStatusBadge.textContent = res.status || 'CANCELLED';
          el.backtestStatusBadge.className = 'badge badge-danger';
        }
        if (el.backtestMessage) el.backtestMessage.textContent = res.message || 'Backtest execution was cancelled.';
        el.btnCancelBacktest.style.display = 'none';
        el.btnRunBacktest.disabled = false;
        showFloatingAlert('WARNING', `Backtest ${targetId} cancelled.`);
      } catch (err) {
        el.btnCancelBacktest.disabled = false;
        showResultModal('Backtest Cancellation Failed', err.message, false);
      }
    });
  }

  function startBacktestPolling(backtestId) {
    if (backtestPollTimer) clearInterval(backtestPollTimer);
    backtestPollTimer = setInterval(async () => {
      try {
        const status = await ApiClient.getBacktestStatus(backtestId);
        if (el.backtestStatusBadge) {
          el.backtestStatusBadge.textContent = status.status;
          el.backtestStatusBadge.className = 'badge ' + (
            status.status === 'COMPLETED' ? 'badge-success' :
            (status.status === 'FAILED' || status.status === 'CANCELLED') ? 'badge-danger' : 'badge-warning'
          );
        }
        if (el.backtestProgressBar) el.backtestProgressBar.style.width = `${status.progress_pct || 10}%`;
        if (el.backtestMessage) el.backtestMessage.textContent = status.message || status.error || '';
        if (status.status === 'COMPLETED') {
          clearInterval(backtestPollTimer);
          backtestPollTimer = null;
          activeBacktestId = null;
          el.btnRunBacktest.disabled = false;
          if (el.btnCancelBacktest) el.btnCancelBacktest.style.display = 'none';
          loadBacktestReport(backtestId);
        } else if (status.status === 'FAILED' || status.status === 'CANCELLED') {
          clearInterval(backtestPollTimer);
          backtestPollTimer = null;
          activeBacktestId = null;
          el.btnRunBacktest.disabled = false;
          if (el.btnCancelBacktest) el.btnCancelBacktest.style.display = 'none';
        }
      } catch (err) {
        clearInterval(backtestPollTimer);
        backtestPollTimer = null;
        activeBacktestId = null;
        el.btnRunBacktest.disabled = false;
        if (el.btnCancelBacktest) el.btnCancelBacktest.style.display = 'none';
      }
    }, 1200);
  }

  async function loadBacktestReport(backtestId) {
    try {
      const rep = await ApiClient.getBacktestReport(backtestId);
      if (!el.backtestResultsCard) return;
      el.backtestResultsCard.style.display = 'flex';
      const m = rep.performance_metrics || {};
      const v = rep.validation_status || {};
      const eq = rep.equity_and_pnl || {};
      if (el.btResultMetrics) {
        const netPnl = Number(eq.total_net_pnl || 0);
        el.btResultMetrics.innerHTML = `
          <div class="metric-row"><span class="metric-label">Mode:</span><span class="badge ${rep.is_synthetic_test ? 'badge-warning' : 'badge-sim'}">${escapeHtml(rep.mode || '')}</span></div>
          <div class="metric-row"><span class="metric-label">Dataset SHA-256:</span><code style="font-size:10px;">${escapeHtml((rep.dataset_sha256 || '').substr(0, 16))}...</code></div>
          <div class="metric-row"><span class="metric-label">Total Trades:</span><span class="metric-value">${Number(m.trade_count || 0)}</span></div>
          <div class="metric-row"><span class="metric-label">Win Rate:</span><span class="metric-value">${Number(m.win_rate || 0).toFixed(1)}%</span></div>
          <div class="metric-row"><span class="metric-label">Net P&amp;L:</span><span class="metric-value ${netPnl >= 0 ? 'val-positive' : 'val-negative'}">${netPnl >= 0 ? '+' : ''}$${netPnl.toFixed(2)}</span></div>
          <div class="metric-row"><span class="metric-label">Profit Factor:</span><span class="metric-value">${Number(m.profit_factor || 0).toFixed(2)}</span></div>
        `;
      }
      if (el.btResultWarnings) {
        const warnings = v.warnings || [];
        el.btResultWarnings.innerHTML = warnings.map(w => `<div class="alert-banner warning" style="margin-top:6px;">&#9888; ${escapeHtml(w)}</div>`).join('');
      }
      if (equityChart && Array.isArray(rep.equity_curve)) equityChart.setData(rep.equity_curve.map(pt => pt.equity || pt.y || 10000), 'equity');
      if (drawdownChart && Array.isArray(rep.drawdown_curve)) drawdownChart.setData(rep.drawdown_curve.map(pt => pt.drawdown_pct || pt.y || 0), 'drawdown');
      if (el.btJsonViewer) el.btJsonViewer.textContent = JSON.stringify(rep, null, 2);
    } catch (err) {
      console.warn('[Dashboard] Failed to load backtest report:', err.message);
    }
  }

  if (el.btnToggleJson && el.btJsonViewer) {
    el.btnToggleJson.addEventListener('click', () => {
      const isHidden = el.btJsonViewer.style.display === 'none';
      el.btJsonViewer.style.display = isHidden ? 'block' : 'none';
      el.btnToggleJson.textContent = isHidden ? 'Hide Raw Report JSON' : 'View Raw Report JSON';
    });
  }

  // --- 13. Modals Management ---
  function openModal(modal) { if (modal) modal.classList.add('active'); }
  function closeModal(modal) { if (modal) modal.classList.remove('active'); }

  document.querySelectorAll('.modal-close, .btn-modal-cancel').forEach(btn => {
    btn.addEventListener('click', (e) => closeModal(e.target.closest('.modal-overlay')));
  });

  if (el.btnAuthKey) {
    el.btnAuthKey.addEventListener('click', () => {
      const input = document.getElementById('auth-key-input');
      if (input) input.value = ApiClient.getApiKey() || '';
      openModal(el.modalAuth);
    });
  }

  const btnSaveAuth = document.getElementById('btn-save-auth');
  if (btnSaveAuth) {
    btnSaveAuth.addEventListener('click', () => {
      const input = document.getElementById('auth-key-input');
      if (input && input.value.trim()) ApiClient.setApiKey(input.value.trim());
      else ApiClient.clearApiKey();
      updateAuthIndicator();
      closeModal(el.modalAuth);
    });
  }

  if (el.btnEmergencyHalt) {
    el.btnEmergencyHalt.addEventListener('click', () => {
      const keyInput = document.getElementById('halt-key-input');
      if (keyInput) keyInput.value = ApiClient.getApiKey() || '';
      const check = document.getElementById('halt-confirm-check');
      if (check) check.checked = false;
      const reason = document.getElementById('halt-reason-input');
      if (reason) reason.value = '';
      openModal(el.modalHalt);
    });
  }

  const btnConfirmHalt = document.getElementById('btn-confirm-halt');
  if (btnConfirmHalt) {
    btnConfirmHalt.addEventListener('click', async () => {
      const check = document.getElementById('halt-confirm-check');
      if (!check || !check.checked) { alert('Operator confirmation checkbox is mandatory.'); return; }
      const reasonInput = document.getElementById('halt-reason-input');
      const reason = reasonInput ? reasonInput.value.trim() : '';
      if (!reason || reason.length < 3) { alert('Operational justification reason is mandatory.'); return; }
      const keyInput = document.getElementById('halt-key-input');
      if (keyInput && keyInput.value.trim()) { ApiClient.setApiKey(keyInput.value.trim()); updateAuthIndicator(); }

      try {
        btnConfirmHalt.disabled = true;
        const res = await ApiClient.triggerEmergencyHalt(reason);
        closeModal(el.modalHalt);
        showResultModal('Emergency Halt Executed', res.message || 'Halted.', res.liquidation_successful);
        loadSystemState();
        loadCircuitBreakers();
      } catch (err) {
        showResultModal('Emergency Halt Failed', err.message, false);
      } finally {
        btnConfirmHalt.disabled = false;
      }
    });
  }

  function openResetModal(breakerType) {
    targetResetBreakerType = breakerType;
    const nameEl = document.getElementById('reset-breaker-name');
    if (nameEl) nameEl.textContent = breakerType;
    const reasonEl = document.getElementById('reset-reason-input');
    if (reasonEl) reasonEl.value = '';
    const keyInput = document.getElementById('reset-key-input');
    if (keyInput) keyInput.value = ApiClient.getApiKey() || '';
    const warningEl = document.getElementById('reset-warning-banner');
    const btnConfirmReset = document.getElementById('btn-confirm-reset');

    const resettable = ['MANUAL_EMERGENCY_STOP', 'CONSECUTIVE_LOSS_LIMIT'].includes(breakerType);
    if (!resettable) {
      if (warningEl) {
        warningEl.style.display = 'block';
        warningEl.textContent = `Safety Invariant: Breaker [${breakerType}] cannot be manually reset.`;
      }
      if (btnConfirmReset) btnConfirmReset.disabled = true;
    } else {
      if (warningEl) warningEl.style.display = 'none';
      if (btnConfirmReset) btnConfirmReset.disabled = false;
    }
    openModal(el.modalReset);
  }

  const btnConfirmReset = document.getElementById('btn-confirm-reset');
  if (btnConfirmReset) {
    btnConfirmReset.addEventListener('click', async () => {
      if (!targetResetBreakerType) return;
      const reasonEl = document.getElementById('reset-reason-input');
      const reason = reasonEl ? reasonEl.value.trim() : '';
      if (!reason || reason.length < 5) { alert('Audit justification (min 5 chars) is mandatory.'); return; }
      const keyInput = document.getElementById('reset-key-input');
      if (keyInput && keyInput.value.trim()) { ApiClient.setApiKey(keyInput.value.trim()); updateAuthIndicator(); }
      try {
        btnConfirmReset.disabled = true;
        const res = await ApiClient.resetCircuitBreaker(targetResetBreakerType, reason);
        closeModal(el.modalReset);
        showResultModal('Circuit Breaker Reset', `Breaker [${res.breaker_type}] reset: ${res.reason}`, true);
        loadCircuitBreakers();
        loadSystemState();
      } catch (err) {
        showResultModal('Reset Rejected', err.message, false);
      } finally {
        btnConfirmReset.disabled = false;
      }
    });
  }

  function showResultModal(title, message, isSuccess) {
    const titleEl = document.getElementById('result-modal-title');
    const msgEl = document.getElementById('result-modal-message');
    if (titleEl) titleEl.textContent = title;
    if (msgEl) {
      msgEl.textContent = message;
      msgEl.className = isSuccess ? 'val-positive' : 'val-negative';
    }
    openModal(el.modalResult);
  }

  function showFloatingAlert(severity, message) {
    if (!el.floatingToast || !el.floatingToastText) return;
    el.floatingToast.className = 'alert-banner toast-banner active ' + (severity === 'CRITICAL' ? 'danger' : severity === 'WARNING' ? 'warning' : 'info');
    el.floatingToastText.textContent = `[${severity}] ${message}`;
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.floatingToast.classList.remove('active'), 6000);
  }

  // --- Initial Boot Sequence ---
  updateAuthIndicator();
  loadSystemState();
  loadAccountSummary();
  loadMarketSnapshot();
  loadMarketCandles();
  loadStrategyStatus();
  loadSandboxState();
  loadPositionHistory();
  loadCircuitBreakers();
  loadRiskStatus();
  loadSystemHealth();
  loadAuditLogs();
  loadAvailableDatasets();
  loadObservationAndDecisionReport();

  // Apply deep-linked workspace tab if specified via ?tab= or #tab-
  const requestedTab =
    new URLSearchParams(window.location.search).get('tab') ||
    (window.location.hash && window.location.hash.startsWith('#tab-') ? window.location.hash.slice(1) : null);
  if (requestedTab) {
    activateWorkspaceTab(requestedTab);
  }

  // Periodic Polling (every 5 seconds)
  setInterval(() => {
    loadSystemState();
    loadAccountSummary();
    loadMarketSnapshot();
    loadStrategyStatus();
    loadSandboxState();
    loadSystemHealth();
  }, 5000);
});
