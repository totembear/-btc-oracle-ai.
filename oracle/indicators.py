"""Индикаторы. Все используют только прошлые и текущую свечу."""
import numpy as np
import pandas as pd


def sma(s, n):
    return s.rolling(n).mean()


def ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


def rma(s, n):
    """Сглаживание Уайлдера."""
    return s.ewm(alpha=1 / n, adjust=False).mean()


def rsi(close, n=14):
    d = close.diff()
    up, down = rma(d.clip(lower=0), n), rma((-d).clip(lower=0), n)
    out = 100 * up / (up + down)
    return out.where((up + down) != 0, 50.0)


def macd(close, fast=12, slow=26, signal=9):
    line = ema(close, fast) - ema(close, slow)
    sig = ema(line, signal)
    return line, sig, line - sig


def bollinger(close, n=20, k=2.0):
    mid, sd = sma(close, n), close.rolling(n).std(ddof=0)
    return mid - k * sd, mid, mid + k * sd


def true_range(df):
    prev = df.close.shift()
    return pd.concat([df.high - df.low, (df.high - prev).abs(), (df.low - prev).abs()], axis=1).max(axis=1)


def atr(df, n=14):
    return rma(true_range(df), n)


def vwap(df, n=24):
    """Скользящий VWAP за n свечей."""
    tp = (df.high + df.low + df.close) / 3
    return (tp * df.volume).rolling(n).sum() / df.volume.rolling(n).sum().replace(0, np.nan)


def stoch_rsi(close, n=14):
    r = rsi(close, n)
    lo, hi = r.rolling(n).min(), r.rolling(n).max()
    return (r - lo) / (hi - lo).replace(0, np.nan)


def adx(df, n=14):
    up, down = df.high.diff(), -df.low.diff()
    plus = up.where((up > down) & (up > 0), 0.0)
    minus = down.where((down > up) & (down > 0), 0.0)
    a = atr(df, n).replace(0, np.nan)
    pdi, mdi = 100 * rma(plus, n) / a, 100 * rma(minus, n) / a
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    return rma(dx.fillna(0), n)


def obv(df):
    return (np.sign(df.close.diff()).fillna(0) * df.volume).cumsum()


def mfi(df, n=14):
    tp = (df.high + df.low + df.close) / 3
    flow, d = tp * df.volume, tp.diff()
    pos = flow.where(d > 0, 0.0).rolling(n).sum()
    neg = flow.where(d < 0, 0.0).rolling(n).sum()
    return (100 * pos / (pos + neg)).where((pos + neg) != 0, 50.0)
