"""Отбор методов на первых 60% истории, проверка на последних 40%, с поправкой на число попыток."""
import json
import sys
from pathlib import Path

import numpy as np

from oracle import config, data
from research.methods import all_methods

SPLIT = 0.6
SHIFTS = 2000


def evaluate(pos, ret, cost):
    """pos, ret уже без перекрытия. Статистика - связь позиции с доходностью сверх общего дрейфа."""
    active = pos != 0
    n = int(active.sum())
    if n < 30:
        return None
    pnl = pos[active] * (np.exp(ret[active]) - 1)
    moved = ret[active] != 0
    return {"n": n, "hit": float((np.sign(ret[active]) == pos[active])[moved].mean()),
            "gross": float(pnl.mean()), "net": float(pnl.mean() - cost)}


def shift_stats(P, ret, seed=0):
    """Круговой сдвиг позиций сохраняет их автокорреляцию, но рвёт связь с будущим.
    Возвращает t-статистики: настоящие и по каждому сдвигу."""
    r = ret - ret.mean()
    P = P - P.mean(axis=1, keepdims=True)
    norm = np.sqrt((P ** 2).sum(axis=1) * (r ** 2).sum())
    norm[norm == 0] = np.inf
    real = P @ r / norm
    rng = np.random.default_rng(seed)
    shifts = rng.integers(max(1, len(r) // 20), len(r) - max(1, len(r) // 20), SHIFTS)
    null = np.stack([P @ np.roll(r, s) / norm for s in shifts])
    return real, null


def study(df, interval, h):
    cost = 2 * (config.FEE + config.SLIPPAGE)
    methods = all_methods(df)
    names = list(methods)
    step = config.SECONDS[interval]
    close = dict(zip(df.ts.to_numpy(), df.close.to_numpy()))
    fut = np.array([close.get(t + h * step, np.nan) for t in df.ts])
    ret = np.log(fut / df.close.to_numpy())
    idx = np.arange(300, len(df), h)
    idx = idx[np.isfinite(ret[idx])]
    cut = int(len(idx) * SPLIT)
    train, test = idx[:cut], idx[cut:]
    P = np.stack([methods[n].to_numpy() for n in names])

    real, null = shift_stats(P[:, train], ret[train])
    p_train = (1 + (np.abs(null) >= np.abs(real)).sum(axis=0)) / (1 + SHIFTS)
    # направление метода (по описанию или наоборот) фиксируется по обучающей части
    sign = np.where(real < 0, -1.0, 1.0)
    p_family = (1 + (np.abs(null).max(axis=1)[:, None] >= np.abs(real)).sum(axis=0)) / (1 + SHIFTS)
    # методы с менее чем 30 сигналами на обучении не отбираются
    p_train = np.where([(P[i, train] != 0).sum() >= 30 for i in range(len(names))], p_train, 1.0)
    order = np.argsort(p_train)
    passed = p_train[order] <= 0.10 * np.arange(1, len(order) + 1) / len(order)  # Бенджамини-Хохберг, FDR 10%
    chosen = set(order[: np.max(np.flatnonzero(passed)) + 1]) if passed.any() else set()

    real_t, null_t = shift_stats(P[:, test] * sign[:, None], ret[test], seed=1)
    p_test = (1 + (null_t >= real_t).sum(axis=0)) / (1 + SHIFTS)
    rows = []
    for i, name in enumerate(names):
        a = evaluate(sign[i] * P[i, train], ret[train], cost)
        b = evaluate(sign[i] * P[i, test], ret[test], cost)
        confirmed = bool(i in chosen and b and p_test[i] * max(len(chosen), 1) < 0.05)
        rows.append({"method": name, "inverted": bool(sign[i] < 0), "train": a, "test": b,
                     "p_train": float(p_train[i]), "p_family": float(p_family[i]), "p_test": float(p_test[i]),
                     "selected": i in chosen, "confirmed": confirmed,
                     "tradable": bool(confirmed and b["net"] > 0)})
    up = ret[test][ret[test] != 0] > 0
    return {"methods": len(names), "train_n": len(train), "test_n": len(test),
            "test_from": int(df.ts.iloc[test[0]]), "test_up_share": float(up.mean()),
            "test_median_abs_move": float(np.median(np.abs(ret[test]))), "cost": cost, "rows": rows}


def summary(res):
    lines = ["# Проверка методов анализа графика", ""]
    for key, r in res.items():
        sel = [x for x in r["rows"] if x["selected"]]
        conf = [x for x in r["rows"] if x["confirmed"]]
        lines += [f"## Горизонт {key}",
                  f"Методов: {r['methods']}. Отобрано на обучении: {len(sel)}. Подтверждено на новых данных: {len(conf)}. "
                  f"Прибыльно после издержек: {sum(x['tradable'] for x in conf)}. "
                  f"Доля растущих периодов на проверке: {r['test_up_share']:.1%}.", "",
                  "| Метод | Угадано (обуч.) | Угадано (проверка) | Итог сделки после издержек | p (проверка) | Статус |",
                  "|---|---|---|---|---|---|"]
        rows = sorted(r["rows"], key=lambda x: (not x["confirmed"], not x["selected"], x["p_train"]))[:12]
        for x in rows:
            a, b = x["train"], x["test"]
            if not (a and b):
                continue
            status = "подтверждён" if x["confirmed"] else "не подтвердился" if x["selected"] else "не отобран"
            lines.append(f"| {x['method']}{' (наоборот)' if x['inverted'] else ''} | {a['hit']:.1%} | {b['hit']:.1%} "
                         f"(n={b['n']}) | {b['net']:+.3%} | {x['p_test']:.3f} | {status} |")
        lines.append("")
    return "\n".join(lines)


def main():
    out = Path("research/results")
    out.mkdir(parents=True, exist_ok=True)
    frames = {}
    for interval, days in (("1h", config.HISTORY_DAYS_1H), ("1d", config.HISTORY_DAYS_1D)):
        df, q, source, _ = data.load(interval, days)
        frames[interval] = df
        print(interval, source, q.as_dict())
    res = {k: study(frames[c["interval"]], c["interval"], c["h"]) for k, c in config.HORIZONS.items()}
    (out / "methods.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (out / "METHODS.md").write_text(summary(res), encoding="utf-8")
    print(summary(res))


if __name__ == "__main__":
    sys.exit(main())
