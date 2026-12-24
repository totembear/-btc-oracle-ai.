"""Методы анализа графика как позиции: +1 (ждём рост), -1 (падение), 0 (нет сигнала).
Каждое значение использует только свечи до текущей включительно."""
import numpy as np
import pandas as pd

from oracle import indicators as ind


def _pos(df, up, down):
    up, down = up.fillna(False).to_numpy(bool), down.fillna(False).to_numpy(bool)
    return pd.Series(up.astype(float) - down.astype(float), index=df.index)


def supertrend(df, n=10, k=3.0):
    a = ind.atr(df, n).to_numpy()
    mid = ((df.high + df.low) / 2).to_numpy()
    c = df.close.to_numpy()
    up, lo = mid + k * a, mid - k * a
    trend = np.ones(len(df))
    for i in range(1, len(df)):
        if c[i - 1] <= up[i - 1]:
            up[i] = min(up[i], up[i - 1])
        if c[i - 1] >= lo[i - 1]:
            lo[i] = max(lo[i], lo[i - 1])
        trend[i] = 1 if c[i] > up[i - 1] else -1 if c[i] < lo[i - 1] else trend[i - 1]
    return pd.Series(trend, index=df.index)


def psar(df, step=0.02, top=0.2):
    h, l = df.high.to_numpy(), df.low.to_numpy()
    trend = np.ones(len(df))
    sar, ep, af = l[0], h[0], step
    for i in range(1, len(df)):
        sar += af * (ep - sar)
        t = trend[i - 1]
        if t == 1:
            sar = min(sar, l[i - 1], l[max(i - 2, 0)])
            if l[i] < sar:
                t, sar, ep, af = -1, ep, l[i], step
            elif h[i] > ep:
                ep, af = h[i], min(af + step, top)
        else:
            sar = max(sar, h[i - 1], h[max(i - 2, 0)])
            if h[i] > sar:
                t, sar, ep, af = 1, ep, h[i], step
            elif l[i] < ep:
                ep, af = l[i], min(af + step, top)
        trend[i] = t
    return pd.Series(trend, index=df.index)


def all_methods(df):
    o, h, l, c, v = df.open, df.high, df.low, df.close, df.volume
    out = {}
    add = lambda name, up, down: out.__setitem__(name, _pos(df, up, down))

    for f, s in ((10, 50), (20, 100), (50, 200)):
        add(f"Пересечение SMA {f}/{s}", ind.sma(c, f) > ind.sma(c, s), ind.sma(c, f) < ind.sma(c, s))
        add(f"Пересечение EMA {f}/{s}", ind.ema(c, f) > ind.ema(c, s), ind.ema(c, f) < ind.ema(c, s))
    ma200 = ind.sma(c, 200)
    add("Цена относительно SMA200", c > ma200, c < ma200)
    for n in (6, 24, 72, 168):
        add(f"Импульс {n} свечей", c > c.shift(n), c < c.shift(n))
        add(f"Разворот против {n} свечей", c < c.shift(n), c > c.shift(n))
    line, sig, hist = ind.macd(c)
    add("MACD выше сигнальной", line > sig, line < sig)
    add("MACD выше нуля", line > 0, line < 0)
    r = ind.rsi(c)
    add("RSI: перепроданность/перекупленность", r < 30, r > 70)
    add("RSI: по тренду (>55 / <45)", r > 55, r < 45)
    sr = ind.stoch_rsi(c)
    add("Stochastic RSI: экстремумы", sr < 0.1, sr > 0.9)
    lo, mid, hi = ind.bollinger(c)
    add("Боллинджер: возврат от границ", c < lo, c > hi)
    add("Боллинджер: пробой границ", c > hi, c < lo)
    for n in (20, 55):
        top, bot = h.rolling(n).max().shift(), l.rolling(n).min().shift()
        add(f"Пробой канала Дончиана {n}", c > top, c < bot)
        add(f"Ложный пробой уровней {n}", (l < bot) & (c > bot), (h > top) & (c < top))
    st, sar = supertrend(df), psar(df)
    add("Supertrend", st > 0, st < 0)
    add("Parabolic SAR", sar > 0, sar < 0)
    mid_of = lambda n: (h.rolling(n).max() + l.rolling(n).min()) / 2
    tenkan, kijun = mid_of(9), mid_of(26)
    a, b = ((tenkan + kijun) / 2).shift(26), mid_of(52).shift(26)
    add("Ишимоку: облако", (c > a) & (c > b), (c < a) & (c < b))
    add("Ишимоку: Tenkan/Kijun", tenkan > kijun, tenkan < kijun)
    strong = ind.adx(df) > 25
    e20, e50 = ind.ema(c, 20), ind.ema(c, 50)
    add("Тренд с фильтром ADX>25", strong & (e20 > e50), strong & (e20 < e50))
    obv = ind.obv(df)
    add("OBV против своей средней", obv > ind.sma(obv, 50), obv < ind.sma(obv, 50))
    m = ind.mfi(df)
    add("MFI: экстремумы", m < 20, m > 80)
    tp = (h + l + c) / 3
    mad = tp.rolling(20).apply(lambda x: np.abs(x - x.mean()).mean(), raw=True)
    cci = (tp - ind.sma(tp, 20)) / (0.015 * mad)
    add("CCI: пробой ±100", cci > 100, cci < -100)
    vw = ind.vwap(df)
    add("Цена относительно VWAP24", c > vw, c < vw)
    spike = v > 3 * v.rolling(100).median()
    add("Всплеск объёма по направлению", spike & (c > o), spike & (c < o))
    add("Всплеск объёма против направления", spike & (c < o), spike & (c > o))
    if df.taker_buy.notna().all():
        share = (df.taker_buy / v.replace(0, np.nan)).rolling(6).mean()
        add("Перевес агрессивных покупок", share > 0.52, share < 0.48)

    # Фибоначчи: откат 50-61,8% внутри диапазона 100 свечей в сторону тренда
    top, bot = h.rolling(100).max(), l.rolling(100).min()
    where = (c - bot) / (top - bot).replace(0, np.nan)
    rising = ind.ema(c, 100) > ind.ema(c, 100).shift(20)
    add("Откат Фибоначчи 50–61,8%", rising & where.between(0.382, 0.5), ~rising & where.between(0.5, 0.618))

    # структура рынка по блокам из 20 свечей
    hh, ll = h.rolling(20).max(), l.rolling(20).min()
    add("Структура HH/HL против LH/LL", (hh > hh.shift(20)) & (ll > ll.shift(20)), (hh < hh.shift(20)) & (ll < ll.shift(20)))
    add("Дивергенция RSI", (l <= l.rolling(30).min()) & (r > r.rolling(30).min() + 5),
        (h >= h.rolling(30).max()) & (r < r.rolling(30).max() - 5))

    # свечные модели
    body, rng = (c - o), (h - l).replace(0, np.nan)
    upper, lower = h - np.maximum(o, c), np.minimum(o, c) - l
    down_before, up_before = c.shift() < c.shift(6), c.shift() > c.shift(6)
    add("Поглощение", (body > 0) & (body.shift() < 0) & (c > o.shift()) & (o <= c.shift()),
        (body < 0) & (body.shift() > 0) & (c < o.shift()) & (o >= c.shift()))
    add("Молот / падающая звезда", down_before & (lower > 2 * body.abs()) & (upper < body.abs()),
        up_before & (upper > 2 * body.abs()) & (lower < body.abs()))
    big = body.abs() > 0.6 * rng
    add("Три белых солдата / три вороны", (body > 0) & (body.shift() > 0) & (body.shift(2) > 0) & big,
        (body < 0) & (body.shift() < 0) & (body.shift(2) < 0) & big)
    doji = body.abs() < 0.1 * rng
    add("Доджи после движения", doji & down_before, doji & up_before)
    return out
