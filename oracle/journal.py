"""Журнал прогнозов: только дозапись, записи связаны хэшами. Исходы пишутся в отдельный файл."""
import hashlib
import json

import numpy as np

from . import config

GENESIS = "0" * 64


def _read(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _append(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False, sort_keys=True) + "\n")


def _digest(entry):
    body = {k: v for k, v in entry.items() if k != "hash"}
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


class Journal:
    def __init__(self, directory=None):
        d = directory or config.DATA_DIR
        self.path, self.outcomes_path = d / "journal.jsonl", d / "outcomes.jsonl"

    def entries(self):
        return _read(self.path)

    def outcomes(self):
        return {o["id"]: o for o in _read(self.outcomes_path)}

    def verify(self):
        prev = GENESIS
        for e in self.entries():
            if e["prev_hash"] != prev or _digest(e) != e["hash"]:
                return False
            prev = e["hash"]
        return True

    def publish(self, horizon, candle_close, created_at, payload):
        """Одна запись на горизонт и слот расписания; существующие не переписываются."""
        every = config.HORIZONS[horizon]["every"]
        entries = self.entries()
        slot = candle_close // every
        if any(e["horizon"] == horizon and e["candle_close"] // every == slot for e in entries):
            return None
        h = config.HORIZONS[horizon]
        length = h["h"] * config.SECONDS[h["interval"]]
        entry = {
            "id": f"{horizon}:{candle_close}", "horizon": horizon,
            "candle_close": candle_close, "target_time": candle_close + length,
            "created_at": created_at,
            # опоздавший прогноз (часть горизонта уже прошла) не идёт в статистику
            "late": created_at - candle_close > 0.25 * length,
            "model_version": config.MODEL_VERSION,
            "prev_hash": entries[-1]["hash"] if entries else GENESIS,
            **payload,
        }
        entry["hash"] = _digest(entry)
        _append(self.path, entry)
        return entry

    def resolve(self, candles, source):
        """candles: {interval: DataFrame}. Исход = цена закрытия свечи, кончающейся в target_time."""
        done = self.outcomes()
        added = 0
        for e in self.entries():
            if e["id"] in done:
                continue
            interval = config.HORIZONS[e["horizon"]]["interval"]
            df = candles.get(interval)
            if df is None or e["data_source"] != source.get(interval):
                continue
            row = df[df.ts + config.SECONDS[interval] == e["target_time"]]
            if row.empty:
                continue
            price = float(row.close.iloc[0])
            ret = float(np.log(price / e["price"]))
            actual = "up" if ret > e["flat_threshold"] else "down" if ret < -e["flat_threshold"] else "flat"
            p = e["probs"]
            _append(self.outcomes_path, {
                "id": e["id"], "price": price, "return": ret, "actual": actual,
                "error": ret - e["expected_return"],
                "hit": max(p, key=p.get) == actual,
                "in_range": e["range"][0] <= price <= e["range"][1],
                "brier": sum((p[k] - (k == actual)) ** 2 for k in p),
            })
            added += 1
        return added

    def stats(self):
        out, res, entries = {}, self.outcomes(), self.entries()
        for h in config.HORIZONS:
            done = [res[e["id"]] for e in entries if e["horizon"] == h and not e["late"] and e["id"] in res]
            n = len(done)
            out[h] = {"resolved": n} if not n else {
                "resolved": n,
                "accuracy": sum(o["hit"] for o in done) / n,
                "brier": sum(o["brier"] for o in done) / n,
                "range_coverage": sum(o["in_range"] for o in done) / n,
                "mae": sum(abs(o["error"]) for o in done) / n,
            }
        return out
