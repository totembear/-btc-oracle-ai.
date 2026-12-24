"""Один цикл: данные -> проверка -> прогнозы -> журнал -> новости -> JSON для интерфейса."""
import json
import logging
import os
import time

from . import backtest, config, data, news
from .journal import Journal

log = logging.getLogger("oracle")


def _write(path, obj):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    os.replace(tmp, path)


def run(out_dir=None, now_s=None, loader=data.load, news_collector=news.collect, journal=None):
    now_s = int(now_s or time.time())
    out = out_dir or config.DATA_DIR
    out.mkdir(parents=True, exist_ok=True)
    journal = journal or Journal()
    status = {"generated_at": now_s, "errors": [], "data": {}}
    candles, source = {}, {}
    for interval, days in (("1h", config.HISTORY_DAYS_1H), ("1d", config.HISTORY_DAYS_1D)):
        try:
            df, q, src, errs = loader(interval, days, now_s=now_s)
            candles[interval], source[interval] = df, src
            status["data"][interval] = {"source": src, **q.as_dict()}
            status["errors"] += errs
        except data.SourceError as e:
            status["errors"].append(f"Свечи {interval}: {e}")

    intact = journal.verify()
    status["journal_intact"] = intact
    if not intact:
        status["errors"].append("Журнал повреждён или изменён: новые записи не добавляются")

    forecasts, reports = {}, {}
    for name, cfg in config.HORIZONS.items():
        interval, h = cfg["interval"], cfg["h"]
        if interval not in candles:
            forecasts[name] = {"available": False, "reason": "нет свежих рыночных данных"}
            continue
        try:
            df = candles[interval]
            report, state = backtest.run(df, interval, h)
            fc = backtest.live_forecast(df, interval, h, report, state)
            close = int(df.ts.iloc[-1]) + config.SECONDS[interval]
            payload = {k: fc[k] for k in ("price", "probs", "range", "expected_return", "expected_volatility",
                                          "flat_threshold", "features", "weights")}
            payload.update(data_source=source[interval], has_edge=report["has_edge"])
            if intact:
                journal.publish(name, close, now_s, payload)
            reports[name] = report
            forecasts[name] = {"available": True, "candle_close": close,
                               "target_time": close + h * config.SECONDS[interval],
                               "has_edge": report["has_edge"], "skill": report["skill_vs_baseline"], **fc}
        except Exception as e:  # сбой одного горизонта не должен ронять остальные
            log.exception("horizon %s", name)
            forecasts[name] = {"available": False, "reason": str(e)}
            status["errors"].append(f"Прогноз {name}: {e}")

    if intact:
        journal.resolve(candles, source)

    try:
        items, errs = news_collector(now_s=now_s)
        status["errors"] += errs
    except Exception as e:
        items, errs = [], [str(e)]
        status["errors"].append(f"Новости: {e}")

    published = journal.entries()
    resolved = journal.outcomes()
    recent = [{k: e[k] for k in ("horizon", "candle_close", "created_at", "target_time", "price",
                                 "probs", "range", "late", "has_edge")}
              | {"outcome": resolved.get(e["id"])} for e in published[-60:]]
    _write(out / "forecast.json", {"generated_at": now_s, "horizons": forecasts})
    _write(out / "backtest.json", {"generated_at": now_s, "horizons": reports,
                                   "costs": {"fee": config.FEE, "slippage": config.SLIPPAGE},
                                   "live": journal.stats(), "recent": recent[::-1]})
    _write(out / "news.json", {"generated_at": now_s, "items": items})
    _write(out / "status.json", status)
    return status
