/**
 * XAUUSD AI TRADER v2.1 — Telemetry WebSocket Manager
 * 
 * INVARIANTS:
 * 1. Strictly observational: Transmits only PING heartbeats; all trading controls use REST.
 * 2. Exponential backoff with jitter on disconnect.
 * 3. Stale feed detection when heartbeat/ticks lapse beyond watchdog timeout.
 */

class TelemetryWebSocket {
  constructor(options = {}) {
    this.endpoint = options.endpoint || '/ws/telemetry';
    this.reconnectInitialMs = options.reconnectInitialMs || 1000;
    this.reconnectMaxMs = options.reconnectMaxMs || 10000;
    this.watchdogTimeoutMs = options.watchdogTimeoutMs || 15000;
    this.pingIntervalMs = options.pingIntervalMs || 15000;

    this.socket = null;
    this.currentBackoffMs = this.reconnectInitialMs;
    this.reconnectTimer = null;
    this.watchdogTimer = null;
    this.pingTimer = null;
    this.isExplicitlyClosed = false;
    this.lastMessageTime = 0;

    // Callbacks
    this.onStatusChange = options.onStatusChange || (() => {});
    this.onEvent = options.onEvent || (() => {});
  }

  connect() {
    this.isExplicitlyClosed = false;
    this._cleanup();

    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const wsUrl = `${protocol}//${window.location.host}${this.endpoint}`;

    this.onStatusChange('CONNECTING', { url: wsUrl });

    try {
      this.socket = new WebSocket(wsUrl);

      this.socket.onopen = () => {
        this.currentBackoffMs = this.reconnectInitialMs;
        this.lastMessageTime = Date.now();
        this.onStatusChange('CONNECTED', { url: wsUrl });
        this._startWatchdog();
        this._startPing();
      };

      this.socket.onmessage = (event) => {
        this.lastMessageTime = Date.now();
        this._resetWatchdog();

        try {
          const payload = JSON.parse(event.data);
          if (payload.type === 'PONG') {
            return;
          }
          this.onEvent(payload);
        } catch (e) {
          // Plain string keepalive
          if (event.data === 'pong') return;
        }
      };

      this.socket.onerror = (error) => {
        this.onStatusChange('ERROR', { error });
      };

      this.socket.onclose = (event) => {
        this._stopPing();
        this._stopWatchdog();
        if (!this.isExplicitlyClosed) {
          this.onStatusChange('DISCONNECTED', { code: event.code, reason: event.reason });
          this._scheduleReconnect();
        } else {
          this.onStatusChange('CLOSED', {});
        }
      };
    } catch (err) {
      this.onStatusChange('ERROR', { error: err });
      this._scheduleReconnect();
    }
  }

  disconnect() {
    this.isExplicitlyClosed = true;
    this._cleanup();
    if (this.socket) {
      try {
        this.socket.close();
      } catch (e) {}
      this.socket = null;
    }
    this.onStatusChange('CLOSED', {});
  }

  _scheduleReconnect() {
    if (this.reconnectTimer || this.isExplicitlyClosed) return;

    // Exponential backoff + jitter
    const jitter = Math.random() * 500;
    const delay = Math.min(this.currentBackoffMs + jitter, this.reconnectMaxMs);
    this.currentBackoffMs = Math.min(this.currentBackoffMs * 1.5, this.reconnectMaxMs);

    this.onStatusChange('RECONNECTING', { delayMs: Math.round(delay) });
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      this.connect();
    }, delay);
  }

  _startPing() {
    this._stopPing();
    this.pingTimer = setInterval(() => {
      if (this.socket && this.socket.readyState === WebSocket.OPEN) {
        try {
          this.socket.send(JSON.stringify({ type: 'PING', timestamp: Date.now() }));
        } catch (e) {}
      }
    }, this.pingIntervalMs);
  }

  _stopPing() {
    if (this.pingTimer) {
      clearInterval(this.pingTimer);
      this.pingTimer = null;
    }
  }

  _startWatchdog() {
    this._stopWatchdog();
    this.watchdogTimer = setInterval(() => {
      const elapsed = Date.now() - this.lastMessageTime;
      if (elapsed > this.watchdogTimeoutMs) {
        this.onStatusChange('STALE', { elapsedMs: elapsed });
      }
    }, 5000);
  }

  _resetWatchdog() {
    // If we were stale, transitioning to CONNECTED on active tick
    const elapsed = Date.now() - this.lastMessageTime;
    if (elapsed <= this.watchdogTimeoutMs) {
      this.onStatusChange('CONNECTED', {});
    }
  }

  _stopWatchdog() {
    if (this.watchdogTimer) {
      clearInterval(this.watchdogTimer);
      this.watchdogTimer = null;
    }
  }

  _cleanup() {
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    this._stopPing();
    this._stopWatchdog();
  }
}
