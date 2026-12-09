/**
 * XAUUSD AI TRADER v2.1 — High-Resolution Canvas Charting Engine
 * 
 * Zero external CDN dependencies. Provides:
 * 1. TerminalChart: Equity Curve ($) and Underwater Drawdown Curve (%)
 * 2. CandlestickChart: Interactive OHLC Candlestick chart with volume, crosshair,
 *    live BID/ASK price lines, Candidate C signal markers, and SL/TP levels.
 */

class TerminalChart {
  constructor(canvasElement) {
    this.canvas = typeof canvasElement === 'string' ? document.getElementById(canvasElement) : canvasElement;
    if (!this.canvas) {
      throw new Error('Canvas element not found');
    }
    this.ctx = this.canvas.getContext('2d');
    this.data = [];
    this.type = 'equity';
    this.theme = {
      bg: '#11141c',
      grid: '#232836',
      text: '#9ca3af',
      equityGreen: '#10b981',
      equityRed: '#ef4444',
      drawdownAmber: '#f59e0b',
      drawdownRed: '#ef4444',
      baseline: '#4b5563'
    };

    this._setupResizeObserver();
  }

  _setupResizeObserver() {
    if (window.ResizeObserver) {
      const ro = new ResizeObserver(() => this.render());
      ro.observe(this.canvas.parentElement || this.canvas);
    } else {
      window.addEventListener('resize', () => this.render());
    }
  }

  setData(dataPoints, type = 'equity') {
    this.data = (dataPoints || []).map((p, idx) => {
      if (typeof p === 'number') return { x: idx, y: p };
      if (typeof p === 'object' && p !== null) return { x: p.x !== undefined ? p.x : idx, y: Number(p.y || 0) };
      return { x: idx, y: 0 };
    });
    this.type = type;
    this.render();
  }

  render() {
    const canvas = this.canvas;
    const ctx = this.ctx;
    const rect = canvas.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    const width = rect.width || 400;
    const height = rect.height || 200;

    canvas.width = width * dpr;
    canvas.height = height * dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    ctx.fillStyle = this.theme.bg;
    ctx.fillRect(0, 0, width, height);

    if (!this.data || this.data.length < 2) {
      ctx.fillStyle = this.theme.text;
      ctx.font = '12px monospace';
      ctx.textAlign = 'center';
      ctx.fillText('Insufficient trade records for curve rendering', width / 2, height / 2);
      return;
    }

    const padding = { top: 20, right: 30, bottom: 25, left: 65 };
    const chartW = width - padding.left - padding.right;
    const chartH = height - padding.top - padding.bottom;

    const yVals = this.data.map(d => d.y);
    let minY = Math.min(...yVals);
    let maxY = Math.max(...yVals);

    if (minY === maxY) {
      minY -= 1;
      maxY += 1;
    }

    const yMargin = (maxY - minY) * 0.08;
    minY -= yMargin;
    maxY += yMargin;

    ctx.strokeStyle = this.theme.grid;
    ctx.lineWidth = 1;
    ctx.fillStyle = this.theme.text;
    ctx.font = '10px monospace';
    ctx.textAlign = 'right';

    const yTicks = 4;
    for (let i = 0; i <= yTicks; i++) {
      const norm = i / yTicks;
      const yVal = maxY - norm * (maxY - minY);
      const py = padding.top + norm * chartH;

      ctx.beginPath();
      ctx.moveTo(padding.left, py);
      ctx.lineTo(width - padding.right, py);
      ctx.stroke();

      const label = this.type === 'drawdown'
        ? `${yVal.toFixed(2)}%`
        : `$${yVal.toLocaleString('en-US', { minimumFractionDigits: 1, maximumFractionDigits: 1 })}`;
      ctx.fillText(label, padding.left - 8, py + 3);
    }

    const getX = (idx) => padding.left + (idx / (this.data.length - 1)) * chartW;
    const getY = (val) => padding.top + ((maxY - val) / (maxY - minY)) * chartH;

    const baselineVal = this.type === 'drawdown' ? 0.0 : (this.data[0] ? this.data[0].y : 0.0);
    if (baselineVal >= minY && baselineVal <= maxY) {
      const bY = getY(baselineVal);
      ctx.strokeStyle = this.theme.baseline;
      ctx.setLineDash([4, 4]);
      ctx.beginPath();
      ctx.moveTo(padding.left, bY);
      ctx.lineTo(width - padding.right, bY);
      ctx.stroke();
      ctx.setLineDash([]);
    }

    const isNetPositive = this.type === 'drawdown'
      ? true
      : (this.data[this.data.length - 1].y >= (this.data[0] ? this.data[0].y : 0));

    let lineColor = isNetPositive ? this.theme.equityGreen : this.theme.equityRed;
    if (this.type === 'drawdown') {
      lineColor = this.theme.drawdownAmber;
    }

    const zeroY = Math.min(Math.max(getY(baselineVal), padding.top), padding.top + chartH);
    const grad = ctx.createLinearGradient(0, padding.top, 0, padding.top + chartH);

    if (this.type === 'drawdown') {
      grad.addColorStop(0, 'rgba(245, 158, 11, 0.05)');
      grad.addColorStop(1, 'rgba(239, 68, 68, 0.25)');
    } else if (isNetPositive) {
      grad.addColorStop(0, 'rgba(16, 185, 129, 0.25)');
      grad.addColorStop(1, 'rgba(16, 185, 129, 0.02)');
    } else {
      grad.addColorStop(0, 'rgba(239, 68, 68, 0.25)');
      grad.addColorStop(1, 'rgba(239, 68, 68, 0.02)');
    }

    ctx.fillStyle = grad;
    ctx.beginPath();
    ctx.moveTo(getX(0), zeroY);
    for (let i = 0; i < this.data.length; i++) {
      ctx.lineTo(getX(i), getY(this.data[i].y));
    }
    ctx.lineTo(getX(this.data.length - 1), zeroY);
    ctx.closePath();
    ctx.fill();

    ctx.strokeStyle = lineColor;
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(getX(0), getY(this.data[0].y));
    for (let i = 1; i < this.data.length; i++) {
      ctx.lineTo(getX(i), getY(this.data[i].y));
    }
    ctx.stroke();

    ctx.strokeStyle = this.theme.grid;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(padding.left, height - padding.bottom);
    ctx.lineTo(width - padding.right, height - padding.bottom);
    ctx.stroke();

    ctx.fillStyle = this.theme.text;
    ctx.textAlign = 'center';
    ctx.fillText('0', padding.left, height - 8);
    ctx.fillText(`${Math.floor(this.data.length / 2)}`, padding.left + chartW / 2, height - 8);
    ctx.fillText(`${this.data.length - 1}`, width - padding.right, height - 8);
  }
}

class CandlestickChart {
  constructor(canvasElement, onHoverCallback = null) {
    this.canvas = typeof canvasElement === 'string' ? document.getElementById(canvasElement) : canvasElement;
    if (!this.canvas) {
      throw new Error('Candlestick canvas element not found');
    }
    this.ctx = this.canvas.getContext('2d');
    this.onHover = onHoverCallback;
    this.candles = [];
    this.liveQuote = null; // { bid, ask }
    this.positionMarkers = null; // { entry_price, sl_price, tp_price, direction }
    this.signalMarkers = []; // [{ timestamp_utc, direction, entry_price }]
    this.hoverIdx = -1;
    this.hoverPos = null;

    this.theme = {
      bg: '#0e1118',
      grid: '#1e2433',
      text: '#9ca3af',
      bull: '#10b981',
      bear: '#ef4444',
      bid: '#3b82f6',
      ask: '#f59e0b',
      sl: '#ef4444',
      tp: '#10b981',
      entry: '#e5e7eb',
      crosshair: '#4b5563'
    };

    this._bindEvents();
    this._setupResizeObserver();
  }

  _setupResizeObserver() {
    if (window.ResizeObserver) {
      const ro = new ResizeObserver(() => this.render());
      ro.observe(this.canvas.parentElement || this.canvas);
    } else {
      window.addEventListener('resize', () => this.render());
    }
  }

  _bindEvents() {
    this.canvas.addEventListener('mousemove', (e) => {
      if (!this.candles.length) return;
      const rect = this.canvas.getBoundingClientRect();
      const x = e.clientX - rect.left;
      const y = e.clientY - rect.top;
      const padding = { left: 16, right: 72 };
      const chartW = Math.max(1, rect.width - padding.left - padding.right);
      const rel = (x - padding.left) / chartW;
      const idx = Math.max(0, Math.min(this.candles.length - 1, Math.floor(rel * this.candles.length)));
      this.hoverIdx = idx;
      this.hoverPos = { x, y };
      if (this.onHover && this.candles[idx]) {
        this.onHover(this.candles[idx]);
      }
      this.render();
    });

    this.canvas.addEventListener('mouseleave', () => {
      this.hoverIdx = -1;
      this.hoverPos = null;
      if (this.onHover) this.onHover(null);
      this.render();
    });
  }

  setChartData({ candles, positionMarkers, signalMarkers }) {
    this.candles = Array.isArray(candles) ? candles : [];
    this.positionMarkers = positionMarkers || null;
    this.signalMarkers = Array.isArray(signalMarkers) ? signalMarkers : [];
    this.render();
  }

  setLiveQuote(bid, ask) {
    if (bid && ask && bid > 0 && ask > 0) {
      this.liveQuote = { bid: Number(bid), ask: Number(ask) };
    } else {
      this.liveQuote = null;
    }
    this.render();
  }

  render() {
    const canvas = this.canvas;
    const ctx = this.ctx;
    const rect = canvas.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    const width = rect.width || 600;
    const height = rect.height || 380;

    canvas.width = width * dpr;
    canvas.height = height * dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    ctx.fillStyle = this.theme.bg;
    ctx.fillRect(0, 0, width, height);

    if (!this.candles || this.candles.length === 0) {
      ctx.fillStyle = this.theme.text;
      ctx.font = '13px monospace';
      ctx.textAlign = 'center';
      ctx.fillText('DATA UNAVAILABLE — Awaiting real OHLC candles (no synthetic bars generated)', width / 2, height / 2);
      return;
    }

    const padding = { top: 20, right: 74, bottom: 30, left: 14 };
    const chartW = width - padding.left - padding.right;
    const totalH = height - padding.top - padding.bottom;
    const volH = Math.max(36, Math.floor(totalH * 0.16));
    const priceH = totalH - volH - 10;

    // Price Range (include position SL/TP/Entry if near)
    let minP = Infinity;
    let maxP = -Infinity;
    let maxVol = 0;

    for (const c of this.candles) {
      if (c.low < minP) minP = c.low;
      if (c.high > maxP) maxP = c.high;
      if ((c.volume || 0) > maxVol) maxVol = c.volume || 0;
    }

    if (this.positionMarkers) {
      for (const px of [this.positionMarkers.entry_price, this.positionMarkers.sl_price, this.positionMarkers.tp_price]) {
        if (px && px > 0 && Math.abs(px - minP) < minP * 0.15) {
          minP = Math.min(minP, px);
          maxP = Math.max(maxP, px);
        }
      }
    }

    if (minP === maxP) {
      minP -= 1.0;
      maxP += 1.0;
    }
    const padP = (maxP - minP) * 0.08;
    minP -= padP;
    maxP += padP;

    const getY = (p) => padding.top + ((maxP - p) / (maxP - minP)) * priceH;
    const stepX = chartW / this.candles.length;
    const candleW = Math.max(2, Math.min(12, stepX * 0.68));
    const getCenterX = (i) => padding.left + (i + 0.5) * stepX;

    // Horizontal Grid & Right-Side Price Axis
    ctx.strokeStyle = this.theme.grid;
    ctx.lineWidth = 1;
    ctx.fillStyle = this.theme.text;
    ctx.font = '10px monospace';
    ctx.textAlign = 'left';

    const rows = 5;
    for (let i = 0; i <= rows; i++) {
      const norm = i / rows;
      const py = padding.top + norm * priceH;
      const pVal = maxP - norm * (maxP - minP);
      ctx.beginPath();
      ctx.moveTo(padding.left, py);
      ctx.lineTo(width - padding.right, py);
      ctx.stroke();
      ctx.fillText(pVal.toFixed(2), width - padding.right + 6, py + 3);
    }

    // Volume & Candlesticks
    const volTop = padding.top + priceH + 10;
    for (let i = 0; i < this.candles.length; i++) {
      const c = this.candles[i];
      const cx = getCenterX(i);
      const isBull = c.close >= c.open;
      const color = isBull ? this.theme.bull : this.theme.bear;

      // Volume bar
      if (maxVol > 0) {
        const vh = ((c.volume || 0) / maxVol) * volH;
        ctx.fillStyle = isBull ? 'rgba(16, 185, 129, 0.25)' : 'rgba(239, 68, 68, 0.25)';
        ctx.fillRect(cx - candleW / 2, volTop + (volH - vh), candleW, vh);
      }

      // Wick
      ctx.strokeStyle = color;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(cx, getY(c.high));
      ctx.lineTo(cx, getY(c.low));
      ctx.stroke();

      // Body
      const openY = getY(c.open);
      const closeY = getY(c.close);
      const bodyTop = Math.min(openY, closeY);
      const bodyH = Math.max(1.5, Math.abs(closeY - openY));
      ctx.fillStyle = color;
      ctx.fillRect(cx - candleW / 2, bodyTop, candleW, bodyH);
    }

    // Helper for horizontal overlay price lines
    const drawOverlayLine = (price, label, color, dashed = true, yOffset = 0) => {
      if (!price || price < minP || price > maxP) return;
      const y = getY(price);
      const pillY = Math.max(padding.top + 8, Math.min(padding.top + priceH - 8, y + yOffset));
      ctx.save();
      ctx.strokeStyle = color;
      ctx.lineWidth = 1;
      if (dashed) ctx.setLineDash([4, 4]);
      ctx.beginPath();
      ctx.moveTo(padding.left, y);
      ctx.lineTo(width - padding.right, y);
      ctx.stroke();
      ctx.setLineDash([]);
      ctx.fillStyle = color;
      ctx.fillRect(width - padding.right + 2, pillY - 8, 68, 16);
      ctx.fillStyle = '#090b10';
      ctx.font = 'bold 10px monospace';
      ctx.textAlign = 'left';
      ctx.fillText(`${label} ${price.toFixed(1)}`, width - padding.right + 4, pillY + 3);
      ctx.restore();
    };

    // Active Position SL / TP / Entry Overlays
    if (this.positionMarkers) {
      drawOverlayLine(this.positionMarkers.sl_price, 'SL', this.theme.sl, true);
      drawOverlayLine(this.positionMarkers.tp_price, 'TP', this.theme.tp, true);
      drawOverlayLine(this.positionMarkers.entry_price, 'ENT', this.theme.entry, true);
    }

    // Live BID / ASK Lines (only when genuinely ONLINE; separate pills cleanly when tight)
    if (this.liveQuote) {
      const yBid = getY(this.liveQuote.bid);
      const yAsk = getY(this.liveQuote.ask);
      const tight = Math.abs(yBid - yAsk) < 16;
      drawOverlayLine(this.liveQuote.bid, 'BID', this.theme.bid, true, tight ? 9 : 0);
      drawOverlayLine(this.liveQuote.ask, 'ASK', this.theme.ask, true, tight ? -9 : 0);
    }

    // Signal Markers
    if (this.signalMarkers && this.signalMarkers.length) {
      for (const sig of this.signalMarkers) {
        const sigTime = new Date(sig.timestamp_utc).getTime();
        let bestIdx = -1;
        let bestDiff = Infinity;
        for (let i = 0; i < this.candles.length; i++) {
          const d = Math.abs(new Date(this.candles[i].timestamp_utc).getTime() - sigTime);
          if (d < bestDiff) {
            bestDiff = d;
            bestIdx = i;
          }
        }
        if (bestIdx >= 0 && bestDiff <= 3600 * 4 * 1000) {
          const cx = getCenterX(bestIdx);
          const c = this.candles[bestIdx];
          ctx.fillStyle = sig.direction === 'BUY' ? this.theme.bull : this.theme.bear;
          ctx.font = 'bold 12px sans-serif';
          ctx.textAlign = 'center';
          if (sig.direction === 'BUY') {
            ctx.fillText('▲', cx, Math.min(padding.top + priceH - 2, getY(c.low) + 14));
          } else {
            ctx.fillText('▼', cx, Math.max(padding.top + 12, getY(c.high) - 6));
          }
        }
      }
    }

    // X-Axis Time Labels (include MM-DD when spanning multiple UTC days)
    ctx.fillStyle = this.theme.text;
    ctx.font = '10px monospace';
    ctx.textAlign = 'center';
    const firstTs = new Date(this.candles[0].timestamp_utc);
    const lastTs = new Date(this.candles[this.candles.length - 1].timestamp_utc);
    const multiDay = (
      firstTs.getUTCFullYear() !== lastTs.getUTCFullYear() ||
      firstTs.getUTCMonth() !== lastTs.getUTCMonth() ||
      firstTs.getUTCDate() !== lastTs.getUTCDate()
    );
    const labelCount = Math.min(5, this.candles.length);
    for (let k = 0; k < labelCount; k++) {
      const idx = Math.min(this.candles.length - 1, Math.floor((k / Math.max(1, labelCount - 1)) * (this.candles.length - 1)));
      const ts = new Date(this.candles[idx].timestamp_utc);
      const hhmm = `${String(ts.getUTCHours()).padStart(2, '0')}:${String(ts.getUTCMinutes()).padStart(2, '0')}`;
      const lbl = multiDay
        ? `${String(ts.getUTCMonth() + 1).padStart(2, '0')}-${String(ts.getUTCDate()).padStart(2, '0')} ${hhmm}`
        : hhmm;
      ctx.fillText(lbl, getCenterX(idx), height - 10);
    }

    // Crosshair
    if (this.hoverIdx >= 0 && this.hoverPos) {
      const cx = getCenterX(this.hoverIdx);
      ctx.save();
      ctx.strokeStyle = this.theme.crosshair;
      ctx.setLineDash([3, 3]);
      ctx.beginPath();
      ctx.moveTo(cx, padding.top);
      ctx.lineTo(cx, height - padding.bottom);
      ctx.stroke();
      if (this.hoverPos.y >= padding.top && this.hoverPos.y <= padding.top + priceH) {
        ctx.beginPath();
        ctx.moveTo(padding.left, this.hoverPos.y);
        ctx.lineTo(width - padding.right, this.hoverPos.y);
        ctx.stroke();
      }
      ctx.restore();
    }
  }
}
