import json
import shutil
import subprocess
from pathlib import Path

import httpx
import numpy as np
import pandas as pd
import pytest
from conftest import make

from oracle import backtest, config, data, features, indicators as ind, news, pipeline
from oracle.journal import Journal

ROOT = Path(__file__).resolve().parent.parent


def test_rsi_extremes():
    up = pd.Series(np.arange(1, 60, dtype=float))
    assert ind.rsi(up).iloc[-1] == 100
    assert ind.rsi(pd.Series([5.0] * 60)).iloc[-1] == 50


def test_features_have_no_lookahead(candles):
    full, _ = features.build(candles, "1h")
    cut, _ = features.build(candles.iloc[:2000], "1h")
    pd.testing.assert_frame_equal(full.iloc[:2000], cut)


def test_targets_do_not_jump_over_gaps(candles):
    holed = candles.drop(index=1000).reset_index(drop=True)
    _, s = features.build(holed, "1h")
    r, _, y = features.targets(holed, "1h", 1, s)
    assert np.isnan(r.iloc[999]) and np.isnan(y.iloc[999])


def test_quality_control(candles):
    df = candles.copy()
    df.loc[10, "high"] = 1.0                       # невозможная свеча
    df = pd.concat([df.drop(index=500), df.iloc[[20]]])  # пропуск и дубликат
    now = int(candles.ts.iloc[-1]) + 3600
    clean, q = data.clean(df, "1h", now)
    assert (q.invalid, q.duplicates, q.missing, q.stale) == (1, 1, 2, False)
    assert data.clean(df, "1h", now + 6 * 3600)[1].stale
    assert len(data.clean(df, "1h", now - 1)[0]) == len(clean) - 1  # незакрытая свеча отброшена


def test_fallback_to_coinbase(tmp_path, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    end = 1_760_000_400 // 3600 * 3600

    def handler(req):
        if "binance" in req.url.host:
            return httpx.Response(451)
        start = int(pd.Timestamp(req.url.params["start"]).timestamp())
        stop = int(pd.Timestamp(req.url.params["end"]).timestamp())
        return httpx.Response(200, json=[[t, 9, 11, 10, 10.5, 3] for t in range(stop // 3600 * 3600, start - 1, -3600)])

    client = httpx.Client(transport=httpx.MockTransport(handler))
    df, q, src, errs = data.load("1h", 5, now_s=end, client=client, cache_dir=tmp_path)
    assert src == "coinbase:BTC-USD" and errs and q.missing == 0
    assert df.iloc[0][["open", "high", "low", "close"]].tolist() == [10, 11, 9, 10.5]


def test_all_sources_down(tmp_path, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    with pytest.raises(data.SourceError):
        data.load("1h", 5, client=client, cache_dir=tmp_path)


def test_random_walk_gives_no_edge():
    """Главная защита от самообмана: на случайном блуждании преимущества быть не должно."""
    report, _ = backtest.run(make(5000, seed=3), "1h", 1)
    assert not report["has_edge"]


def test_real_pattern_is_detected():
    report, state = backtest.run(make(5000, momentum=0.35, seed=4), "1h", 1)
    assert report["has_edge"] and report["skill_vs_baseline"] > 0.01
    assert abs(sum(state["weights"].values()) - 1) < 1e-9


def test_weights_fall_back_to_baseline():
    y = np.array([0, 1, 2] * 10)
    good = np.full((30, 3), 1 / 3)
    bad = np.tile([0.8, 0.1, 0.1], (30, 1))
    assert backtest.weights_from({"baseline": good, "technical": bad}, y) == {"baseline": 1.0, "technical": 0.0}


def test_journal_is_append_only_and_tamper_evident(tmp_path):
    j = Journal(tmp_path)
    payload = {"price": 100.0, "probs": {"down": 0.2, "flat": 0.3, "up": 0.5}, "range": [99, 102],
               "expected_return": 0.0, "flat_threshold": 0.002, "data_source": "binance:BTCUSDT"}
    t = 1_759_996_800
    assert j.publish("1h", t, t + 60, payload)
    assert j.publish("1h", t, t + 120, {**payload, "price": 1.0}) is None
    assert j.publish("1h", t + 3600, t + 3660, payload)
    candles = {"1h": pd.DataFrame({"ts": [t], "close": [100.0]})}
    assert j.resolve(candles, {"1h": "coinbase:BTC-USD"}) == 0  # чужой источник не годится
    assert j.resolve(candles, {"1h": "binance:BTCUSDT"}) == 1
    out = j.outcomes()[f"1h:{t}"]
    assert out["actual"] == "flat" and out["price"] == 100.0 and out["in_range"]
    assert j.stats()["1h"]["resolved"] == 1 and j.verify()
    j.path.write_text(j.path.read_text().replace('"up": 0.5', '"up": 0.9', 1))
    assert not j.verify()


def test_news_parsing_and_dedupe():
    rss = b"""<rss version="2.0"><channel><item><title>Bitcoin ETF sees record inflows</title>
    <link>https://a.example/1</link><pubDate>Thu, 24 Dec 2026 05:00:00 GMT</pubDate></item>
    <item><title>Bad link</title><link>javascript:alert(1)</link><pubDate>Thu, 24 Dec 2026 05:00:00 GMT</pubDate></item></channel></rss>"""
    items = [news.classify(i, 0.8) for i in news.parse_feed(rss, "A")]
    assert len(items) == 1 and items[0]["topic"] == "ETF" and items[0]["tone"] > 0
    twin = {**items[0], "source": "B", "url": "https://b.example/2"}
    merged = news.dedupe(items + [twin])
    assert len(merged) == 1 and merged[0]["also"] == ["B"]


def test_pipeline_end_to_end(tmp_path, monkeypatch):
    now = 1_760_000_400 // 86400 * 86400 + 120
    frames = {"1h": make(4000, end=now - 120), "1d": make(1500, "1d", end=now - 120)}

    def loader(interval, days, now_s):
        df, q = data.clean(frames[interval], interval, now_s)
        return df, q, "test", []

    status = pipeline.run(tmp_path, now, loader, lambda now_s: ([], ["RSS: нет связи"]), Journal(tmp_path))
    fc = json.loads((tmp_path / "forecast.json").read_text())["horizons"]
    for name in config.HORIZONS:
        assert fc[name]["available"], fc[name]
        assert sum(fc[name]["probs"].values()) == pytest.approx(1)
        assert fc[name]["range"][0] < fc[name]["range"][1]
    assert status["journal_intact"] and len(Journal(tmp_path).entries()) == 3


def test_pipeline_without_data(tmp_path):
    def loader(*a, **k):
        raise data.SourceError("нет связи")

    pipeline.run(tmp_path, 1_760_000_000, loader, lambda now_s: ([], []), Journal(tmp_path))
    fc = json.loads((tmp_path / "forecast.json").read_text())["horizons"]
    assert not any(v["available"] for v in fc.values())


@pytest.mark.skipif(not shutil.which("node"), reason="нужен node")
def test_js_indicators_match_python(candles):
    df = candles.iloc[:300]
    script = ("const T=require('./web/indicators.js');const b=JSON.parse(require('fs').readFileSync(0));"
              "const c=b.map(x=>x.close);const l=a=>a[a.length-1];const bb=T.bollinger(c);"
              "console.log(JSON.stringify([l(T.sma(c,20)),l(T.ema(c,50)),l(T.rsi(c)),l(T.macd(c).hist),l(bb.hi),l(T.vwap(b))]))")
    out = subprocess.run(["node", "-e", script], input=df.to_json(orient="records"), capture_output=True,
                         text=True, cwd=ROOT, check=True)
    c = df.close
    want = [ind.sma(c, 20), ind.ema(c, 50), ind.rsi(c), ind.macd(c)[2], ind.bollinger(c)[2], ind.vwap(df)]
    assert json.loads(out.stdout) == pytest.approx([s.iloc[-1] for s in want], rel=1e-6)
