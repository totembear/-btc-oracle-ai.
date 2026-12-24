'use strict';
const API = 'https://data-api.binance.vision', WS = 'wss://data-stream.binance.vision';
const $ = s => document.querySelector(s);
// Весь внешний текст вставляется только как текстовые узлы.
function el(tag, attrs, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) n.setAttribute(k, v);
  n.append(...kids.flat().filter(k => k != null && k !== false));
  return n;
}
const card = (title, ...kids) => el('div', { class: 'card' }, title && el('h3', {}, title), ...kids);
const row = (k, v, cls) => el('div', { class: 'row' }, el('span', { class: 'muted' }, k), el('span', { class: cls || '' }, v));
const usd = v => v.toLocaleString('ru-RU', { maximumFractionDigits: v > 1000 ? 0 : 2 }) + ' $';
const pct = (v, d = 1) => v == null ? '—' : (v * 100).toFixed(d) + '%';
const signed = (v, d = 2) => (v > 0 ? '+' : '') + pct(v, d);
const num = (v, d = 3) => v == null ? '—' : v.toFixed(d);
const when = s => new Date(s * 1000).toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
const HNAME = { '1h': '1 час', '24h': '24 часа', '7d': '7 дней' };
const CLS = { up: 'Рост', flat: 'Боковик', down: 'Падение' };
const store = { get(k, d) { try { return JSON.parse(localStorage.getItem(k)) ?? d; } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* недоступно */ } } };

const state = { tf: store.get('tf', '1h'), layers: store.get('layers', ['ema20', 'ema50', 'levels', 'forecast', 'news']), fh: '24h', newsMin: 1, bars: [] };
const data = { forecast: null, backtest: null, news: null, status: null };

document.querySelectorAll('nav button').forEach(b => b.onclick = () => {
  document.querySelectorAll('nav button,.tab').forEach(x => x.classList.remove('on'));
  b.classList.add('on');
  $('#' + b.dataset.tab).classList.add('on');
  if (b.dataset.tab === 'chart') { if (!chart) buildChart(); else chart.timeScale().scrollToRealTime(); }
  scrollTo(0, 0);
});

// ---------- живые данные Binance ----------
async function ticker() {
  try {
    const t = await (await fetch(`${API}/api/v3/ticker/24hr?symbol=BTCUSDT`)).json();
    showPrice(+t.lastPrice, +t.priceChangePercent / 100);
    $('#conn').textContent = 'онлайн ' + new Date().toLocaleTimeString('ru-RU');
  } catch { $('#conn').textContent = 'нет связи с Binance'; }
}
function showPrice(p, ch) {
  $('#price').textContent = usd(p);
  $('#change').textContent = signed(ch) + ' за 24 ч';
  $('#change').className = ch >= 0 ? 'up' : 'down';
}

// ---------- график ----------
let chart, candles, volume, lines = {}, priceLines = [], markers, ws, loadSeq = 0;
const LAYERS = { sma20: 'SMA20', ema20: 'EMA20', ema50: 'EMA50', ema200: 'EMA200', bb: 'Боллинджер', vwap: 'VWAP24', rsi: 'RSI', macd: 'MACD', levels: 'Уровни', forecast: 'Прогноз', news: 'Новости' };
const TFS = ['1m', '5m', '15m', '30m', '1h', '4h', '1d', '1w'];

function chips(box, items, isOn, onClick) {
  box.replaceChildren(...items.map(([key, label]) => {
    const b = el('button', isOn(key) ? { class: 'on' } : {}, label);
    b.onclick = () => { onClick(key); chips(box, items, isOn, onClick); };
    return b;
  }));
}

function buildChart() {
  const LC = LightweightCharts;
  chart = LC.createChart($('#chartbox'), {
    autoSize: true,
    layout: { background: { color: '#14171c' }, textColor: '#8b94a3', attributionLogo: true },
    grid: { vertLines: { color: '#222831' }, horzLines: { color: '#222831' } },
    timeScale: { timeVisible: true, borderColor: '#2b313a' },
    localization: { locale: 'ru-RU' },
  });
  chips($('#tfs'), TFS.map(t => [t, t]), k => k === state.tf, k => { state.tf = k; store.set('tf', k); loadCandles(); });
  chips($('#layers'), Object.entries(LAYERS), k => state.layers.includes(k), k => {
    state.layers = state.layers.includes(k) ? state.layers.filter(x => x !== k) : [...state.layers, k];
    store.set('layers', state.layers);
    drawLayers(true);
  });
  loadCandles();
}

async function loadCandles() {
  const seq = ++loadSeq, tf = state.tf;
  ws?.close();
  try {
    const r = await fetch(`${API}/api/v3/klines?symbol=BTCUSDT&interval=${tf}&limit=1000`);
    if (!r.ok) throw new Error(r.status);
    const raw = await r.json();
    if (seq !== loadSeq) return;
    state.bars = raw.map(k => ({ time: k[0] / 1000, open: +k[1], high: +k[2], low: +k[3], close: +k[4], volume: +k[5] }));
  } catch {
    if (seq === loadSeq) $('#levels').textContent = 'Не удалось загрузить свечи Binance. Проверьте связь и переключите таймфрейм.';
    return;
  }
  drawLayers(true);
  connect(tf, seq);
}

function connect(tf, seq) {
  ws = new WebSocket(`${WS}/ws/btcusdt@kline_${tf}`);
  let last = 0;
  ws.onmessage = e => {
    if (seq !== loadSeq) return;
    const k = JSON.parse(e.data).k;
    const bar = { time: k.t / 1000, open: +k.o, high: +k.h, low: +k.l, close: +k.c, volume: +k.v };
    const prev = state.bars[state.bars.length - 1];
    if (prev && prev.time === bar.time) state.bars[state.bars.length - 1] = bar; else state.bars.push(bar);
    candles.update(bar);
    volume.update(vol(bar));
    if (Date.now() - last > 5000) { last = Date.now(); drawLayers(false); }
    $('#price').textContent = usd(bar.close);
  };
  // после обрыва перезагружаем историю, чтобы не осталось дыр
  ws.onclose = () => setTimeout(() => { if (seq === loadSeq) loadCandles(); }, 5000);
}
const vol = b => ({ time: b.time, value: b.volume, color: b.close >= b.open ? '#26a69a66' : '#ef535066' });
const points = (arr) => arr.map((v, i) => v == null ? { time: state.bars[i].time } : { time: state.bars[i].time, value: v });

function drawLayers(full) {
  if (!chart || !state.bars.length) return;
  const LC = LightweightCharts, on = k => state.layers.includes(k), bars = state.bars, c = bars.map(b => b.close);
  if (full) {
    Object.values(lines).forEach(s => chart.removeSeries(s));
    lines = {};
    if (candles) { chart.removeSeries(candles); chart.removeSeries(volume); }
    while (chart.panes().length > 1) chart.removePane(chart.panes().length - 1);
    candles = chart.addSeries(LC.CandlestickSeries, { upColor: '#26a69a', downColor: '#ef5350', borderVisible: false, wickUpColor: '#26a69a', wickDownColor: '#ef5350' });
    volume = chart.addSeries(LC.HistogramSeries, { priceScaleId: '', priceFormat: { type: 'volume' }, lastValueVisible: false, priceLineVisible: false });
    volume.priceScale().applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
    candles.setData(bars);
    volume.setData(bars.map(vol));
    priceLines = [];
    markers = null;
  }
  const line = (key, values, color, pane = 0, style = 0) => {
    if (!lines[key]) lines[key] = chart.addSeries(LC.LineSeries, { color, lineWidth: 1, lineStyle: style, lastValueVisible: false, priceLineVisible: false }, pane);
    lines[key].setData(points(values));
  };
  if (on('sma20')) line('sma20', TA.sma(c, 20), '#ffffff');
  if (on('ema20')) line('ema20', TA.ema(c, 20), '#f7931a');
  if (on('ema50')) line('ema50', TA.ema(c, 50), '#42a5f5');
  if (on('ema200')) line('ema200', TA.ema(c, 200), '#ab47bc');
  if (on('vwap')) line('vwap', TA.vwap(bars), '#ffee58');
  if (on('bb')) { const b = TA.bollinger(c); line('bbh', b.hi, '#607d8b'); line('bbl', b.lo, '#607d8b'); }
  let pane = 1;
  if (on('rsi')) line('rsi', TA.rsi(c), '#ce93d8', pane++);
  if (on('macd')) { const m = TA.macd(c); line('macd', m.line, '#42a5f5', pane); line('msig', m.sig, '#f7931a', pane); }
  chart.panes().slice(1).forEach(p => p.setHeight(90));

  priceLines.forEach(p => candles.removePriceLine(p));
  priceLines = [];
  const mark = (price, color, title, style = 2) => priceLines.push(candles.createPriceLine({ price, color, title, lineStyle: style, lineWidth: 1, axisLabelVisible: true }));
  const lv = TA.levels(bars.slice(-300));
  if (on('levels')) {
    lv.support.forEach(l => mark(l.price, '#26a69a', 'П'));
    lv.resistance.forEach(l => mark(l.price, '#ef5350', 'С'));
  }
  const f = data.forecast?.horizons[state.fh];
  if (on('forecast') && f?.available && f.target_time > Date.now() / 1000) {
    mark(f.range[0], '#f7931a', `${state.fh} низ`, 1);
    mark(f.range[1], '#f7931a', `${state.fh} верх`, 1);
  }
  const fmt = l => l.length ? l.map(x => `${usd(x.price)} (${x.touches}×)`).join(', ') : 'нет';
  $('#levels').replaceChildren(row('Поддержка', fmt(lv.support), 'up'), row('Сопротивление', fmt(lv.resistance), 'down'));

  // новости привязываются к свече, в которую вышли
  const items = on('news') ? (data.news?.items || []).filter(n => n.power >= 2 && n.published >= bars[0].time) : [];
  const byBar = new Map();
  for (const n of items) {
    let t = null;
    for (let i = bars.length - 1; i >= 0; i--) if (bars[i].time <= n.published) { t = bars[i].time; break; }
    if (t != null) byBar.set(t, (byBar.get(t) || 0) + 1);
  }
  const ms = [...byBar].sort((a, b) => a[0] - b[0]).map(([time, n]) => ({ time, position: 'aboveBar', shape: 'circle', color: '#f7931a', text: n > 1 ? `N${n}` : 'N' }));
  if (!markers) markers = LC.createSeriesMarkers(candles, ms); else markers.setMarkers(ms);
}

// ---------- экраны ----------
const probBar = p => el('div', { class: 'bar' }, ['down', 'flat', 'up'].map(k => el('div', { class: k, style: `width:${p[k] * 100}%` })));
const probRow = p => el('div', { class: 'row' }, ['down', 'flat', 'up'].map(k => el('span', { class: k }, `${CLS[k]} ${pct(p[k], 0)}`)));
const scenarios = p => Object.entries(p).sort((a, b) => b[1] - a[1]);

function marketState(f) {
  const x = f?.features;
  if (!x) return 'нет данных';
  const trend = x.adx < 0.2 ? 'без выраженного тренда' : x.e50 > 0 && x.e200 > 0 ? 'восходящий тренд' : x.e50 < 0 && x.e200 < 0 ? 'нисходящий тренд' : 'переходное состояние';
  const v = x.vr > 1.3 ? 'волатильность повышена' : x.vr < 0.75 ? 'волатильность низкая' : 'волатильность обычная';
  return `${trend}, ${v}`;
}

function renderForecastCard(name) {
  const f = data.forecast?.horizons[name];
  if (!f?.available) return card(HNAME[name], el('div', { class: 'muted' }, f?.reason || 'прогноз ещё не рассчитан'));
  const expired = f.target_time < Date.now() / 1000;
  if (!f.has_edge) {
    return card(HNAME[name] + (expired ? ' · устарел' : ''),
      el('div', { class: 'big' }, 'Нет оснований для прогноза'),
      el('div', { class: 'muted' }, 'Модели на истории не превзошли простые частоты исходов. Ниже — эти частоты, а не сигнал.'),
      probBar(f.probs), probRow(f.probs),
      row('Типичный диапазон (80%)', `${usd(f.range[0])} – ${usd(f.range[1])}`),
      row('Действует до', when(f.target_time)));
  }
  const s = scenarios(f.probs);
  return card(HNAME[name] + (expired ? ' · устарел' : ''),
    el('div', { class: 'big ' + s[0][0] }, `Основной сценарий: ${CLS[s[0][0]].toLowerCase()} ${pct(s[0][1], 0)}`),
    el('div', { class: 'muted' }, `Альтернативный: ${CLS[s[1][0]].toLowerCase()} ${pct(s[1][1], 0)}`),
    probBar(f.probs), probRow(f.probs),
    row('Диапазон (80%)', `${usd(f.range[0])} – ${usd(f.range[1])}`),
    row('Действует до', when(f.target_time)));
}

function confidence(f, r) {
  if (!f.has_edge) return 'отсутствует: преимущество не доказано';
  const s = scenarios(f.probs);
  return r && r.skill_vs_baseline > 0.02 && s[0][1] - s[1][1] > 0.1 ? 'умеренная' : 'низкая';
}

function renderDash() {
  const f = data.forecast?.horizons['24h'];
  const x = f?.features;
  const st = data.status;
  $('#dash').replaceChildren(
    el('div', { class: 'grid' },
      card('Волатильность 24 ч', el('div', { class: 'big' }, f?.available ? '±' + pct(f.expected_volatility, 2) : '—'), el('small', {}, x ? `${x.vr.toFixed(2)}× от нормы` : '')),
      card('Состояние рынка', el('div', {}, marketState(f)))),
    renderForecastCard('24h'), renderForecastCard('1h'), renderForecastCard('7d'),
    card('Данные',
      row('Последнее обновление', st ? when(st.generated_at) : 'ещё не было'),
      st && Object.entries(st.data).map(([k, q]) => row(`Свечи ${k}`, `${q.source}, пропусков ${q.missing}`)),
      st && row('Журнал прогнозов', st.journal_intact ? 'цепочка цела' : 'ПОВРЕЖДЁН', st.journal_intact ? 'up' : 'down'),
      st?.errors.map(e => el('div', { class: 'muted' }, '⚠ ' + e))),
    el('p', { class: 'muted' }, 'Аналитика, а не финансовая рекомендация. Приложение не торгует и не хранит ключи. Торговые сигналы появятся только после проверки моделей (этап 5): сейчас NO TRADE.'));
}

function renderForecast() {
  const box = $('#forecast'), bar = el('div', { class: 'chips' });
  chips(bar, Object.entries(HNAME), k => k === state.fh, k => { state.fh = k; renderForecast(); drawLayers(false); });
  const f = data.forecast?.horizons[state.fh], r = data.backtest?.horizons[state.fh];
  if (!f?.available) return box.replaceChildren(bar, renderForecastCard(state.fh));
  box.replaceChildren(bar, renderForecastCard(state.fh),
    card('Показатели',
      row('Цена на момент прогноза', usd(f.price)),
      row('Свеча закрыта', when(f.candle_close)),
      row('Ожидаемая доходность', signed(f.expected_return)),
      row('Ожидаемая волатильность', '±' + pct(f.expected_volatility, 2)),
      row('Боковик — это движение в пределах', '±' + pct(f.flat_threshold, 2)),
      row('Уверенность модели', confidence(f, r))),
    card('Прогноз отменяется, если',
      el('div', {}, `• цена выйдет за ${usd(f.range[0])} – ${usd(f.range[1])}`),
      el('div', {}, '• волатильность вырастет в 1,5 раза'),
      el('div', {}, `• наступит ${when(f.target_time)}`)),
    card('Что влияет в модели A1',
      el('div', { class: 'muted' }, `Вес A1 в итоговом прогнозе: ${pct(f.weights.technical, 0)}`),
      f.drivers.map(d => row(d.name, d.effect > 0 ? 'поддерживает' : 'против', d.effect > 0 ? 'up' : 'down'))),
    card('Вклад моделей', el('div', { class: 'scroll' }, el('table', {},
      el('tr', {}, ['Модель', 'Пад.', 'Бок.', 'Рост', 'Вес'].map(t => el('th', {}, t))),
      Object.entries(f.model_probs).map(([m, p]) => el('tr', {}, el('td', {}, r?.models[m]?.title || m), p.map(v => el('td', {}, pct(v, 0))), el('td', {}, pct(f.weights[m], 0)))))),
      el('div', { class: 'muted' }, 'Микроструктура (B) и новости (C) пока не подключены к прогнозу.')));
}

function renderPerf() {
  const b = data.backtest, box = $('#perf');
  if (!b) return box.replaceChildren(card('Точность', 'Проверка ещё не запускалась.'));
  const out = [];
  for (const [h, r] of Object.entries(b.horizons)) {
    const s = r.strategy, live = b.live[h];
    out.push(card(`${HNAME[h]} · проверка на истории`,
      row('Период', `${when(r.test_from)} – ${when(r.test_to)}`),
      row('Примеров / независимых', `${r.n_test} / ${r.n_independent}`),
      row('Преимущество над базой (Brier)', signed(r.skill_vs_baseline), r.has_edge ? 'up' : 'flat'),
      row('95% интервал', `${signed(r.skill_ci95[0])} … ${signed(r.skill_ci95[1])}`),
      row('Вывод', r.has_edge ? 'преимущество статистически заметно' : 'преимущество не доказано'),
      el('div', { class: 'scroll' }, el('table', {},
        el('tr', {}, ['Модель', 'Точн.', 'Напр.', 'F1', 'Brier', 'LogLoss'].map(t => el('th', {}, t))),
        [...Object.values(r.models), { title: 'Ансамбль', ...r.ensemble }].map(m => el('tr', {}, el('td', {}, m.title), el('td', {}, pct(m.accuracy)), el('td', {}, pct(m.directional_accuracy)), el('td', {}, num(m.f1, 2)), el('td', {}, num(m.brier, 4)), el('td', {}, num(m.log_loss)))))),
      row('Precision / Recall', `${num(r.ensemble.precision, 2)} / ${num(r.ensemble.recall, 2)}`),
      row('MAE / RMSE доходности', `${pct(r.mae, 2)} / ${pct(r.rmse, 2)}`),
      row('То же у прогноза «0%»', `${pct(r.mae_zero, 2)} / ${pct(r.rmse_zero, 2)}`),
      row('Попадание в диапазон (цель 80%)', pct(r.range_coverage)),
      row('Ошибка калибровки (ECE)', num(r.calibration.ece)),
      el('h3', {}, 'Калибровка: обещано → случилось'),
      r.calibration.bins.map(c => row(`${pct(c.predicted, 0)} (n=${c.n})`, pct(c.observed, 0))),
      el('h3', {}, 'Режимы волатильности'),
      Object.entries(r.regimes).map(([k, v]) => row(`${k} (n=${v.n})`, signed(v.skill))),
      el('h3', {}, 'Гипотетическая торговля с издержками'),
      row('Сделок', String(s.trades)),
      row('Доходность / купил и держи', `${signed(s.total_return, 1)} / ${signed(r.buy_and_hold, 1)}`),
      row('Sharpe', num(s.sharpe, 2)), row('Макс. просадка', pct(s.max_drawdown)), row('Profit factor', num(s.profit_factor, 2))));
    out.push(card(`${HNAME[h]} · реальные прогнозы из журнала`,
      live.resolved ? [row('Проверено', String(live.resolved)), row('Точность', pct(live.accuracy)), row('Brier', num(live.brier, 4)), row('В диапазоне', pct(live.range_coverage)), row('MAE', pct(live.mae, 2))]
        : el('div', { class: 'muted' }, 'Пока нет прогнозов с наступившим сроком.')));
  }
  out.push(card('Последние прогнозы', el('div', { class: 'scroll' }, el('table', {},
    el('tr', {}, ['Время', 'Гориз.', 'П/Б/Р', 'Факт'].map(t => el('th', {}, t))),
    b.recent.slice(0, 30).map(e => el('tr', {}, el('td', {}, when(e.created_at) + (e.late ? ' (опозд.)' : '')), el('td', {}, e.horizon),
      el('td', {}, ['down', 'flat', 'up'].map(k => Math.round(e.probs[k] * 100)).join('/')),
      el('td', { class: e.outcome?.actual || '' }, e.outcome ? `${CLS[e.outcome.actual]} ${signed(e.outcome.return)}` : 'ждём'))))),
    el('a', { href: 'data/journal.jsonl', target: '_blank' }, 'Полный журнал')));
  box.replaceChildren(...out);
}

function renderNews() {
  chips($('#newsfilter'), [[1, 'Все'], [2, 'Важные'], [3, 'Критичные']], k => k === state.newsMin, k => { state.newsMin = k; renderNews(); });
  const items = (data.news?.items || []).filter(n => n.power >= state.newsMin);
  $('#newslist').replaceChildren(
    el('p', { class: 'muted' }, 'Тема, тональность и влияние определяются по словам в заголовке — это грубая оценка. В прогнозы новости пока не входят.'),
    ...(items.length ? items.map(n => card(null,
      el('a', { href: /^https?:\/\//.test(n.url) ? n.url : '#', target: '_blank', rel: 'noopener noreferrer' }, n.title),
      el('div', { class: 'muted' }, `${n.source}${n.also ? ' +' + n.also.length : ''} · ${when(n.published)} · ${n.topic}`),
      el('div', { class: n.tone > 0 ? 'up' : n.tone < 0 ? 'down' : 'flat' }, `${n.direction}, сила ${n.power}/3, горизонт ${n.horizon}`),
      el('small', {}, `${n.kind} · надёжность источника ${pct(n.reliability, 0)} (экспертная) · достоверность оценки ${n.confidence}`)))
      : [card(null, 'Новостей нет.')]));
}

async function loadData() {
  await Promise.all(Object.keys(data).map(async k => {
    try {
      const r = await fetch(`data/${k}.json`, { cache: 'no-store' });
      if (r.ok) data[k] = await r.json();
    } catch { /* остаётся прошлое значение */ }
  }));
  const age = data.status ? Date.now() / 1000 - data.status.generated_at : null;
  $('#banner').hidden = !(age == null || age > 3 * 3600);
  $('#banner').textContent = age == null ? 'Аналитика ещё не рассчитана: запустите обновление (см. README).' : `Аналитика не обновлялась ${Math.round(age / 3600)} ч. Прогнозы могут быть неактуальны.`;
  renderDash(); renderForecast(); renderPerf(); renderNews(); drawLayers(false);
}

if ('serviceWorker' in navigator) navigator.serviceWorker.register('sw.js');
ticker();
loadData();
setInterval(ticker, 15000);
setInterval(loadData, 5 * 60000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) { ticker(); loadData(); } });
