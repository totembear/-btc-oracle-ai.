// Те же формулы, что в oracle/indicators.py (совпадение проверяется тестом).
(function (root) {
  const roll = (a, n, fn) => a.map((_, i) => {
    if (i < n - 1) return null;
    const w = a.slice(i - n + 1, i + 1);
    return w.some(v => v == null) ? null : fn(w, i);
  });
  const mean = w => w.reduce((s, v) => s + v, 0) / w.length;
  const smooth = (a, k) => { let p = null; return a.map(v => (v == null ? null : (p = p == null ? v : p + k * (v - p)))); };
  const sma = (a, n) => roll(a, n, mean);
  const ema = (a, n) => smooth(a, 2 / (n + 1));
  const rma = (a, n) => smooth(a, 1 / n);
  const rsi = (c, n = 14) => {
    const d = c.map((v, i) => (i ? v - c[i - 1] : null));
    const up = rma(d.map(v => v == null ? null : Math.max(v, 0)), n);
    const dn = rma(d.map(v => v == null ? null : Math.max(-v, 0)), n);
    return up.map((u, i) => u == null ? null : (u + dn[i] ? 100 * u / (u + dn[i]) : 50));
  };
  const macd = c => {
    const f = ema(c, 12), s = ema(c, 26), line = f.map((v, i) => v - s[i]), sig = ema(line, 9);
    return { line, sig, hist: line.map((v, i) => v - sig[i]) };
  };
  const bollinger = (c, n = 20, k = 2) => {
    const mid = sma(c, n);
    const sd = roll(c, n, w => { const m = mean(w); return Math.sqrt(mean(w.map(v => (v - m) ** 2))); });
    return { mid, lo: mid.map((m, i) => m == null ? null : m - k * sd[i]), hi: mid.map((m, i) => m == null ? null : m + k * sd[i]) };
  };
  const vwap = (bars, n = 24) => bars.map((_, i) => {
    if (i < n - 1) return null;
    let pv = 0, v = 0;
    for (const b of bars.slice(i - n + 1, i + 1)) { pv += (b.high + b.low + b.close) / 3 * b.volume; v += b.volume; }
    return v ? pv / v : null;
  });
  // Уровни: локальные экстремумы (5 свечей в обе стороны), объединённые в кластеры.
  const levels = (bars, k = 5, tol = 0.004) => {
    const pts = [];
    for (let i = k; i < bars.length - k; i++) {
      const w = bars.slice(i - k, i + k + 1);
      if (bars[i].high === Math.max(...w.map(b => b.high))) pts.push(bars[i].high);
      if (bars[i].low === Math.min(...w.map(b => b.low))) pts.push(bars[i].low);
    }
    pts.sort((a, b) => a - b);
    const groups = [];
    for (const p of pts) {
      const g = groups[groups.length - 1];
      if (g && p / g[0] - 1 < tol) g.push(p); else groups.push([p]);
    }
    const last = bars.length ? bars[bars.length - 1].close : 0;
    const all = groups.filter(g => g.length >= 2).map(g => ({ price: mean(g), touches: g.length }));
    const near = list => list.sort((a, b) => Math.abs(a.price - last) - Math.abs(b.price - last)).slice(0, 3);
    return { support: near(all.filter(l => l.price < last)), resistance: near(all.filter(l => l.price > last)) };
  };
  const api = { sma, ema, rsi, macd, bollinger, vwap, levels };
  if (typeof module !== 'undefined') module.exports = api; else root.TA = api;
})(this);
