"""Синтетические ряды используются ТОЛЬКО в тестах и никогда не попадают в приложение."""
import numpy as np
import pandas as pd
import pytest


def make(n=3000, interval="1h", seed=0, momentum=0.0, end=None):
    step = 3600 if interval == "1h" else 86400
    rng = np.random.default_rng(seed)
    r = np.zeros(n)
    for i in range(1, n):
        r[i] = momentum * r[i - 1] + rng.normal(0, 0.005)
    close = 50000 * np.exp(np.cumsum(r))
    op = np.concatenate([[50000], close[:-1]])
    end = end or 1_760_000_400 // step * step
    vol = rng.lognormal(5, 0.5, n)
    return pd.DataFrame({
        "ts": np.arange(end - n * step, end, step), "open": op,
        "high": np.maximum(op, close) * (1 + rng.random(n) * 0.002),
        "low": np.minimum(op, close) * (1 - rng.random(n) * 0.002),
        "close": close, "volume": vol, "taker_buy": vol * rng.uniform(0.3, 0.7, n)})


@pytest.fixture
def candles():
    return make()
