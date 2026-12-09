/**
 * XAUUSD AI TRADER v2.1 — REST API Client & In-Memory Auth Manager
 * 
 * SECURITY INVARIANTS:
 * 1. API Key is stored STRICTLY in volatile JavaScript closure memory.
 * 2. Never persisted to localStorage, sessionStorage, cookies, or IndexedDB.
 * 3. All requests use same-origin credentials and strict local origins.
 */

const ApiClient = (() => {
  // Volatile in-memory key storage
  let _inMemoryApiKey = null;

  function setApiKey(key) {
    if (typeof key === 'string' && key.trim()) {
      _inMemoryApiKey = key.trim();
    } else {
      _inMemoryApiKey = null;
    }
  }

  function getApiKey() {
    return _inMemoryApiKey;
  }

  function hasApiKey() {
    return Boolean(_inMemoryApiKey && _inMemoryApiKey.length > 0);
  }

  function clearApiKey() {
    _inMemoryApiKey = null;
  }

  async function _request(endpoint, options = {}) {
    const headers = {
      'Accept': 'application/json',
      ...(options.headers || {})
    };

    const reqOptions = { ...options };
    if (reqOptions.body && typeof reqOptions.body === 'object' && !(reqOptions.body instanceof FormData)) {
      headers['Content-Type'] = 'application/json';
      reqOptions.body = JSON.stringify(reqOptions.body);
    }

    // Attach in-memory auth header if present
    if (_inMemoryApiKey) {
      headers['X-API-Key'] = _inMemoryApiKey;
    }

    const config = {
      ...reqOptions,
      headers
    };

    try {
      const response = await fetch(endpoint, config);
      const isJson = (response.headers.get('content-type') || '').includes('application/json');
      const data = isJson ? await response.json() : await response.text();

      if (!response.ok) {
        let errorDetail = 'API request failed';
        if (typeof data === 'object' && data !== null && data.detail) {
          errorDetail = data.detail;
        } else if (typeof data === 'string' && data) {
          errorDetail = data;
        }

        const error = new Error(errorDetail);
        error.status = response.status;
        error.data = data;
        throw error;
      }

      return data;
    } catch (err) {
      if (!err.status) {
        err.status = 0;
        err.message = 'Network error or backend unreachable. Ensure server is running on 127.0.0.1:8000.';
      }
      throw err;
    }
  }

  return {
    // Auth
    setApiKey,
    getApiKey,
    hasApiKey,
    clearApiKey,

    // Account & State Endpoints
    async getSystemState() {
      return _request('/api/state');
    },

    async getAccountSummary() {
      return _request('/api/account/summary');
    },

    async getActivePosition() {
      return _request('/api/positions/active');
    },

    async getPositionHistory(limit = 50, offset = 0) {
      return _request(`/api/positions/history?limit=${limit}&offset=${offset}`);
    },

    async getCircuitBreakers() {
      return _request('/api/circuit-breakers');
    },

    async getAuditLogs(limit = 50, offset = 0, category = null) {
      let url = `/api/audit-logs?limit=${limit}&offset=${offset}`;
      if (category) {
        url += `&category=${encodeURIComponent(category)}`;
      }
      return _request(url);
    },

    // Market, Chart & Candidate C Strategy Endpoints
    async getMarketSnapshot() {
      return _request('/api/market/snapshot');
    },

    async getMarketCandles(timeframe = 'M15', limit = 150, source = 'auto') {
      return _request(`/api/market/candles?timeframe=${encodeURIComponent(timeframe)}&limit=${limit}&source=${encodeURIComponent(source)}`);
    },

    async getStrategyStatus() {
      return _request('/api/strategy/status');
    },

    async getStrategySignals(limit = 30, offset = 0) {
      return _request(`/api/strategy/signals?limit=${limit}&offset=${offset}`);
    },

    // Trade Preview & Paper Trading Endpoints
    async previewPaperTrade(payload) {
      return _request('/api/trade/preview', {
        method: 'POST',
        body: payload
      });
    },

    async submitSandboxOrder(payload) {
      return _request('/api/trade/paper-order', {
        method: 'POST',
        body: payload
      });
    },

    async closePaperPosition(targetMode, reason = 'Manual operator close') {
      return _request('/api/trade/close-position', {
        method: 'POST',
        body: {
          target_mode: targetMode,
          confirmed: true,
          reason
        }
      });
    },

    async getSandboxState() {
      return _request('/api/sandbox/state');
    },

    // Risk, Analytics, System Health, Logs & Config
    async getRiskStatus() {
      return _request('/api/risk/status');
    },

    async getPaperAnalytics() {
      return _request('/api/analytics/paper');
    },

    async getHistoricalBaseline() {
      return _request('/api/analytics/historical-baseline');
    },

    async getObservationSummary(limit = 90) {
      return _request(`/api/observation/summary?limit=${limit}`);
    },

    async getDecisionReport() {
      return _request('/api/analytics/decision-report');
    },

    async getSystemHealth() {
      return _request('/api/system/health');
    },

    async getApplicationLogs(limit = 100, level = 'ALL') {
      return _request(`/api/logs/application?limit=${limit}&level=${encodeURIComponent(level)}`);
    },

    async getReadonlyConfig() {
      return _request('/api/config/readonly');
    },

    // Backtesting Endpoints
    async getAvailableDatasets() {
      return _request('/api/backtest/datasets');
    },

    async listBacktests(limit = 20) {
      return _request(`/api/backtest/list?limit=${limit}`);
    },

    async getBacktestStatus(backtestId) {
      return _request(`/api/backtest/status/${encodeURIComponent(backtestId)}`);
    },

    async getBacktestReport(backtestId) {
      return _request(`/api/backtest/report/${encodeURIComponent(backtestId)}`);
    },

    // Authenticated Mutating Control Endpoints
    async triggerEmergencyHalt(reason) {
      return _request('/api/controls/emergency-halt', {
        method: 'POST',
        body: {
          reason
        }
      });
    },

    async resetCircuitBreaker(breakerType, reason) {
      return _request('/api/controls/reset-breaker', {
        method: 'POST',
        body: {
          breaker_type: breakerType,
          reason
        }
      });
    },

    async runBacktest(payload) {
      return _request('/api/backtest/run', {
        method: 'POST',
        body: payload
      });
    },

    async cancelBacktest(backtestId, reason = 'Cancelled by operator from dashboard') {
      return _request(`/api/backtest/cancel/${encodeURIComponent(backtestId)}`, {
        method: 'POST',
        body: { reason }
      });
    }
  };
})();
