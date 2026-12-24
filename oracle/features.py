"""Признаки и метки. Признаки каузальны; метки смотрят вперёд строго на h свечей по времени."""
import numpy as np
import pandas as pd

from . import config
from . import indicators as ind

FLAT_K = 0.43  # порог "боковика" в сигмах горизонта (около трети случаев при нормальном распределении)

NAMES = {
    "r1": "доходность за 1 свечу", "r3": "импульс 3 свечи", "r12": "импульс 12 свечей",
    "r24": "импульс 24 свечи", "rsi": "RSI", "macd": "гистограмма MACD", "bb": "позиция в Боллинджере",
    "atr": "ATR", "adx": "сила тренда ADX", "mfi": "денежный поток MFI", "e20": "отклонение от EMA20",
    "e50": "отклонение от EMA50", "e200": "отклонение от EMA200", "vw": "отклонение от VWAP",
    "vr": "рост волатильности", "vz": "аномалия объёма", "tb": "доля агрессивных покупок",
    "hs": "час суток (sin)", "hc": "час суток (cos)", "ds": "день недели (sin)", "dc": "день недели (cos)",
}


def sigma(close, interval):
    """EWMA-волатильность лог-доходности одной свечи."""
    r = np.log(close).diff()
    return r.ewm(halflife=24 if interval == "1h" else 20, min_periods=48 if interval == "1h" else 30).std()


def build(df, interval):
    c = df.close
    s = sigma(c, interval).replace(0, np.nan)
    lr = np.log(c)
    f = pd.DataFrame(index=df.index)
    for n in (1, 3, 12, 24):
        f[f"r{n}"] = lr.diff(n) / (s * np.sqrt(n))
    f["rsi"] = ind.rsi(c) / 100
    f["macd"] = ind.macd(c)[2] / c / s
    lo, _, hi = ind.bollinger(c)
    f["bb"] = (c - lo) / (hi - lo).replace(0, np.nan)
    f["atr"] = ind.atr(df) / c / s
    f["adx"] = ind.adx(df) / 100
    f["mfi"] = ind.mfi(df) / 100
    for n in (20, 50, 200):
        f[f"e{n}"] = (c / ind.ema(c, n) - 1) / s
    f["vw"] = (c / ind.vwap(df) - 1) / s
    f["vr"] = s / s.rolling(200, min_periods=100).mean()
    lv = np.log1p(df.volume)
    f["vz"] = (lv - lv.rolling(100).mean()) / lv.rolling(100).std()
    if df.taker_buy.notna().all():
        f["tb"] = (df.taker_buy / df.volume.replace(0, np.nan)).fillna(0.5)
    t = pd.to_datetime(df.ts + config.SECONDS[interval], unit="s", utc=True)
    if interval == "1h":
        f["hs"], f["hc"] = np.sin(2 * np.pi * t.dt.hour / 24), np.cos(2 * np.pi * t.dt.hour / 24)
    f["ds"], f["dc"] = np.sin(2 * np.pi * t.dt.dayofweek / 7), np.cos(2 * np.pi * t.dt.dayofweek / 7)
    f.iloc[:200] = np.nan  # прогрев EMA200
    return f.replace([np.inf, -np.inf], np.nan), s


def targets(df, interval, h, s):
    """Будущая доходность берётся по метке времени: через пропуск в данных не перепрыгиваем."""
    close_at = pd.Series(df.close.values, index=df.ts.values)
    fut = close_at.reindex(df.ts.values + h * config.SECONDS[interval]).to_numpy()
    r = pd.Series(np.log(fut / df.close.to_numpy()), index=df.index)
    sh = s * np.sqrt(h)
    y = pd.Series(1.0, index=df.index)
    y[r > FLAT_K * sh] = 2
    y[r < -FLAT_K * sh] = 0
    y[r.isna() | sh.isna()] = np.nan
    return r, sh, y
