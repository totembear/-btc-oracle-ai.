"""Walk-forward проверка с очисткой (purge) и ансамбль, взвешенный по прошлой вневыборочной точности."""
import numpy as np
import pandas as pd

from . import config, features
from .models import MODELS, TITLES


def brier_rows(p, y):
    return ((p - np.eye(3)[y.astype(int)]) ** 2).sum(axis=1)


def weights_from(oos, y):
    """Вес = превышение над базовым прогнозом по Brier. Никто не лучше -> только базовый."""
    base = brier_rows(oos["baseline"], y).mean()
    skill = {m: max(0.0, 1 - brier_rows(p, y).mean() / base) for m, p in oos.items() if m != "baseline"}
    total = sum(skill.values())
    w = {m: (skill.get(m, 0.0) / total if total > 0 else 0.0) for m in oos}
    if total == 0:
        w["baseline"] = 1.0
    return w


def combine(preds, w):
    return sum(w[m] * preds[m] for m in preds)


def block_bootstrap_ci(diff, block, n_boot=1000, seed=1):
    """95% интервал среднего для зависимых наблюдений (перекрывающиеся горизонты)."""
    block = max(1, min(block, len(diff)))
    csum = np.concatenate([[0], np.cumsum(diff)])
    means = (csum[block:] - csum[:-block]) / block
    k = max(1, len(diff) // block)
    rng = np.random.default_rng(seed)
    boot = means[rng.integers(0, len(means), (n_boot, k))].mean(axis=1)
    return float(np.quantile(boot, 0.025)), float(np.quantile(boot, 0.975))


def class_metrics(p, y):
    y = y.astype(int)
    pred = p.argmax(axis=1)
    prec, rec, f1 = [], [], []
    for c in range(3):
        tp = ((pred == c) & (y == c)).sum()
        pr = tp / max((pred == c).sum(), 1)
        rc = tp / max((y == c).sum(), 1)
        prec.append(pr)
        rec.append(rc)
        f1.append(2 * pr * rc / (pr + rc) if pr + rc else 0.0)
    moved = y != 1
    direction = float(((p[moved, 2] > p[moved, 0]) == (y[moved] == 2)).mean()) if moved.any() else None
    return {
        "accuracy": float((pred == y).mean()),
        "directional_accuracy": direction,
        "precision": float(np.mean(prec)), "recall": float(np.mean(rec)), "f1": float(np.mean(f1)),
        "brier": float(brier_rows(p, y).mean()),
        "log_loss": float(-np.log(np.clip(p[np.arange(len(y)), y], 1e-9, 1)).mean()),
    }


def calibration(p, y, bins=10):
    """Надёжность: среди прогнозов с вероятностью X событие должно случаться в X случаев."""
    flat_p = p.ravel()
    hit = np.eye(3)[y.astype(int)].ravel()
    idx = np.minimum((flat_p * bins).astype(int), bins - 1)
    table, ece = [], 0.0
    for b in range(bins):
        m = idx == b
        if m.sum():
            mp, fr = float(flat_p[m].mean()), float(hit[m].mean())
            table.append({"predicted": mp, "observed": fr, "n": int(m.sum())})
            ece += m.mean() * abs(mp - fr)
    return {"bins": table, "ece": float(ece)}


def simulate(p, r, step, periods_per_year, edge=0.10):
    """Гипотетическая торговля без перекрытия позиций, с комиссиями и проскальзыванием."""
    p, r = p[::step], r[::step]
    lean = p[:, 2] - p[:, 0]
    pos = np.where(lean > edge, 1, np.where(lean < -edge, -1, 0))
    cost = 2 * (config.FEE + config.SLIPPAGE)
    pnl = pos * (np.exp(r) - 1) - np.abs(pos) * cost
    equity = np.cumprod(1 + pnl)
    peak = np.maximum.accumulate(np.concatenate([[1.0], equity]))[1:]
    trades = pnl[pos != 0]
    gain, loss = trades[trades > 0].sum(), -trades[trades < 0].sum()
    sd = pnl.std()
    return {
        "trades": int(len(trades)),
        "total_return": float(equity[-1] - 1) if len(equity) else 0.0,
        "sharpe": float(pnl.mean() / sd * np.sqrt(periods_per_year)) if sd > 0 else None,
        "max_drawdown": float((equity / peak - 1).min()) if len(equity) else 0.0,
        "profit_factor": float(gain / loss) if loss > 0 else None,
    }


def run(df, interval, h, folds=8, min_train=800):
    """Возвращает отчёт и всё нужное для живого прогноза."""
    X, s = features.build(df, interval)
    r, sh, y = features.targets(df, interval, h, s)
    step = config.SECONDS[interval]
    valid = X.notna().all(axis=1) & y.notna()
    idx = np.flatnonzero(valid.to_numpy())
    if len(idx) < min_train + folds * max(50, h * 4):
        raise ValueError(f"мало истории: {len(idx)} примеров")
    ts = df.ts.to_numpy()
    first = max(min_train, len(idx) // 2)
    chunks = np.array_split(idx[first:], folds)

    oos = {m: [] for m in MODELS}
    ens, ys, rs, shs, lows, highs, exps, regimes = [], [], [], [], [], [], [], []
    for k, test in enumerate(chunks):
        # purge: исход обучающего примера должен быть известен к моменту первого тестового прогноза
        train = idx[ts[idx] + h * step <= ts[test[0]]]
        Xtr, ytr = X.iloc[train], y.iloc[train].to_numpy()
        preds = {name: cls().fit(Xtr, ytr).predict(X.iloc[test]) for name, cls in MODELS.items()}
        if k:  # веса только по прошлым фолдам
            past = {m: np.vstack(v) for m, v in oos.items()}
            past_y = np.concatenate(ys)
            # исходы последних h прошлых примеров на начало фолда ещё не известны
            known = np.concatenate([ts[c] for c in chunks[:k]]) + h * step <= ts[test[0]]
            w = weights_from({m: v[known] for m, v in past.items()}, past_y[known])
        else:
            w = {m: float(m == "baseline") for m in MODELS}
        for m in MODELS:
            oos[m].append(preds[m])
        ens.append(combine(preds, w))
        ys.append(y.iloc[test].to_numpy())
        rs.append(r.iloc[test].to_numpy())
        shs.append(sh.iloc[test].to_numpy())
        z = (r.iloc[train] / sh.iloc[train]).to_numpy()
        zmean = np.array([z[ytr == c].mean() if (ytr == c).any() else 0.0 for c in range(3)])
        lows.append(np.quantile(z, 0.1) * sh.iloc[test].to_numpy())
        highs.append(np.quantile(z, 0.9) * sh.iloc[test].to_numpy())
        exps.append(ens[-1] @ zmean * sh.iloc[test].to_numpy())
        q = np.quantile(X["vr"].iloc[train], [1 / 3, 2 / 3])
        regimes.append(np.digitize(X["vr"].iloc[test], q))

    # отчёт по фолдам 1..N (фолд 0 нужен только чтобы получить веса)
    cat = lambda v: np.concatenate(v[1:])
    Y, R, E = cat(ys), cat(rs), cat(ens)
    P = {m: cat(v) for m, v in oos.items()}
    lo, hi, ex, reg = cat(lows), cat(highs), cat(exps), cat(regimes)
    diff = brier_rows(P["baseline"], Y) - brier_rows(E, Y)
    block = max(24 if interval == "1h" else 7, h * 2)
    ci = block_bootstrap_ci(diff, block)
    has_edge = ci[0] > 0
    base_brier = brier_rows(P["baseline"], Y).mean()

    per_year = 365 * 86400 / (h * step)
    test_ts = ts[np.concatenate(chunks[1:])]
    report = {
        "n_test": int(len(Y)), "n_independent": int(len(Y) // h),
        "test_from": int(test_ts[0]), "test_to": int(test_ts[-1]), "folds": folds - 1,
        "models": {m: {"title": TITLES[m], **class_metrics(P[m], Y)} for m in MODELS},
        "ensemble": class_metrics(E, Y),
        "skill_vs_baseline": float(1 - brier_rows(E, Y).mean() / base_brier),
        "skill_ci95": [float(ci[0] / base_brier), float(ci[1] / base_brier)],
        "has_edge": bool(has_edge),
        "calibration": calibration(E, Y),
        "mae": float(np.abs(ex - R).mean()), "rmse": float(np.sqrt(((ex - R) ** 2).mean())),
        "mae_zero": float(np.abs(R).mean()), "rmse_zero": float(np.sqrt((R ** 2).mean())),
        "range_coverage": float(((R >= lo) & (R <= hi)).mean()),
        "strategy": simulate(E, R, h, per_year),
        "buy_and_hold": float(np.exp(R[::h].sum()) - 1),
        "regimes": {
            name: {"n": int((reg == i).sum()),
                   "skill": float(1 - brier_rows(E[reg == i], Y[reg == i]).mean()
                                  / brier_rows(P["baseline"][reg == i], Y[reg == i]).mean())}
            for i, name in enumerate(["низкая волатильность", "средняя", "высокая"]) if (reg == i).any()},
    }
    final_w = weights_from({m: np.vstack(v) for m, v in oos.items()}, np.concatenate(ys))
    return report, {"X": X, "y": y, "r": r, "sh": sh, "idx": idx, "weights": final_w}


def live_forecast(df, interval, h, report, state):
    """Прогноз по последней закрытой свече; обучение на всех примерах с известным исходом."""
    X, sh, idx = state["X"], state["sh"], state["idx"]
    row = X.iloc[[-1]]
    if row.isna().any(axis=None):
        raise ValueError("признаки последней свечи неполны")
    Xtr, ytr = X.iloc[idx], state["y"].iloc[idx].to_numpy()
    fitted = {m: cls().fit(Xtr, ytr) for m, cls in MODELS.items()}
    preds = {m: f.predict(row) for m, f in fitted.items()}
    # без подтверждённого преимущества показываются только исторические частоты
    w = state["weights"] if report["has_edge"] else {m: float(m == "baseline") for m in MODELS}
    p = combine(preds, w)[0]
    p = p / p.sum()
    z = (state["r"].iloc[idx] / sh.iloc[idx]).to_numpy()
    zmean = np.array([z[ytr == c].mean() if (ytr == c).any() else 0.0 for c in range(3)])
    s = float(sh.iloc[-1])
    price = float(df.close.iloc[-1])
    cls = int(p.argmax())
    return {
        "price": price,
        "probs": {"down": float(p[0]), "flat": float(p[1]), "up": float(p[2])},
        "model_probs": {m: [float(v) for v in preds[m][0]] for m in MODELS},
        "weights": {m: float(v) for m, v in w.items()},
        "expected_return": float(p @ zmean * s),
        "expected_volatility": s,
        "flat_threshold": features.FLAT_K * s,
        "range": [price * float(np.exp(np.quantile(z, 0.1) * s)), price * float(np.exp(np.quantile(z, 0.9) * s))],
        "drivers": [{"name": features.NAMES.get(n, n), "effect": v}
                    for n, v in fitted["technical"].explain(row, cls)],
        "features": {k: round(float(v), 5) for k, v in row.iloc[0].items()},
    }
