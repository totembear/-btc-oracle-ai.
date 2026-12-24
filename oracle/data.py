"""Загрузка свечей и контроль качества. Пропуски НЕ заполняются."""
import time
from dataclasses import dataclass

import httpx
import numpy as np
import pandas as pd

from . import config

COLS = ["ts", "open", "high", "low", "close", "volume", "taker_buy"]


class SourceError(RuntimeError):
    pass


def _get(client, url, params):
    last = None
    for attempt in range(4):
        try:
            r = client.get(url, params=params)
            if r.status_code == 200:
                return r.json()
            last = f"HTTP {r.status_code}"
            if r.status_code not in (418, 429) and r.status_code < 500:
                break
        except (httpx.HTTPError, ValueError) as e:
            last = type(e).__name__
        time.sleep(2 ** attempt)
    raise SourceError(f"{url}: {last}")


def fetch_binance(client, interval, start_s, end_s):
    """GET /api/v3/klines, по 1000 свечей."""
    step, rows, cur = config.SECONDS[interval], [], start_s
    while cur < end_s:
        batch = _get(client, f"{config.BINANCE_URL}/api/v3/klines",
                     {"symbol": "BTCUSDT", "interval": interval,
                      "startTime": cur * 1000, "limit": 1000})
        if not batch:
            break
        rows += [[k[0] // 1000, *map(float, k[1:6]), float(k[9])] for k in batch]
        cur = batch[-1][0] // 1000 + step
        if len(batch) < 1000:
            break
    return pd.DataFrame(rows, columns=COLS)


def fetch_coinbase(client, interval, start_s, end_s):
    """Резерв: GET /products/BTC-USD/candles, до 300 свечей. Формат: time, low, high, open, close, volume."""
    step, rows, cur = config.SECONDS[interval], [], start_s
    iso = lambda s: pd.Timestamp(s, unit="s", tz="UTC").isoformat()
    while cur < end_s:
        stop = min(cur + 299 * step, end_s)
        batch = _get(client, f"{config.COINBASE_URL}/products/BTC-USD/candles",
                     {"granularity": step, "start": iso(cur), "end": iso(stop)})
        rows += [[int(k[0]), k[3], k[2], k[1], k[4], k[5], np.nan] for k in batch]
        cur = stop + step
        time.sleep(0.15)
    return pd.DataFrame(rows, columns=COLS)


SOURCES = {"binance:BTCUSDT": fetch_binance, "coinbase:BTC-USD": fetch_coinbase}


@dataclass
class Quality:
    rows: int
    duplicates: int
    invalid: int
    missing: int
    anomalies: int
    delay_s: int
    stale: bool

    def as_dict(self):
        return self.__dict__.copy()


def clean(df, interval, now_s):
    """Убирает незакрытые, дублирующиеся и логически невозможные свечи."""
    step = config.SECONDS[interval]
    df = df[df.ts + step <= now_s].sort_values("ts")
    n = len(df)
    df = df.drop_duplicates("ts", keep="last")
    dups = n - len(df)
    px = df[["open", "high", "low", "close"]]
    ok = ((px > 0).all(axis=1) & (df.volume >= 0)
          & (df.high >= px[["open", "close", "low"]].max(axis=1))
          & (df.low <= px[["open", "close", "high"]].min(axis=1)))
    invalid = int((~ok).sum())
    df = df[ok].reset_index(drop=True)
    if df.empty:
        return df, Quality(0, dups, invalid, 0, 0, -1, True)
    missing = int((df.ts.iloc[-1] - df.ts.iloc[0]) // step + 1 - len(df))
    ret = np.log(df.close).diff()
    mad = (ret - ret.median()).abs().median()
    # аномалии только помечаются: резкие движения BTC часто настоящие
    anomalies = int(((ret - ret.median()).abs() > 15 * mad).sum()) if mad > 0 else 0
    delay = int(now_s - (df.ts.iloc[-1] + step))
    return df, Quality(len(df), dups, invalid, missing, anomalies, delay, delay > step + 900)


def load(interval, days, now_s=None, client=None, cache_dir=None):
    """Свечи из кэша + догрузка. Источники не смешиваются между собой."""
    now_s = int(now_s or time.time())
    cache_dir = cache_dir or config.DATA_DIR / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    own = client is None
    client = client or httpx.Client(timeout=20, headers={"User-Agent": "btc-oracle/1.0"})
    errors = []
    try:
        for name, fetch in SOURCES.items():
            path = cache_dir / f"{name.split(':')[0]}_{interval}.csv"
            start = now_s - days * 86400
            cached = pd.read_csv(path) if path.exists() else pd.DataFrame(columns=COLS)
            if len(cached):
                cached = cached[cached.ts >= start]
            since = int(cached.ts.max()) - 3 * config.SECONDS[interval] if len(cached) else start
            try:
                fresh = fetch(client, interval, since, now_s)
            except SourceError as e:
                errors.append(str(e))
                continue
            frames = [f for f in (cached, fresh) if len(f)]
            if not frames:
                errors.append(f"{name}: пустой ответ")
                continue
            df, q = clean(pd.concat(frames, ignore_index=True).astype(float).astype({"ts": "int64"}),
                          interval, now_s)
            if q.stale:
                errors.append(f"{name}: данные устарели на {q.delay_s} с")
                continue
            df.to_csv(path, index=False)
            return df, q, name, errors
    finally:
        if own:
            client.close()
    raise SourceError("; ".join(errors))
