"""Модели. Классы: 0 = падение, 1 = боковик, 2 = рост."""
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

TITLES = {
    "baseline": "Базовый прогноз (частоты)",
    "statistical": "D: статистическая (режимы)",
    "technical": "A1: техническая (логрегрессия)",
    "boosting": "A2: техническая (градиентный бустинг)",
}


def _full(p, classes):
    out = np.full((len(p), 3), 1e-6)
    out[:, classes.astype(int)] = p
    return out / out.sum(axis=1, keepdims=True)


class Baseline:
    def fit(self, X, y):
        self.p = (np.bincount(y.astype(int), minlength=3) + 1) / (len(y) + 3)
        return self

    def predict(self, X):
        return np.tile(self.p, (len(X), 1))


class Statistical:
    """Частоты исходов в режиме (волатильность x импульс), стянутые к общим частотам."""
    PRIOR = 200

    def _cell(self, X):
        v = np.digitize(X["vr"], self.vq)
        m = np.digitize(X["r24"], self.mq)
        return v * 3 + m

    def fit(self, X, y):
        self.vq = np.quantile(X["vr"], [1 / 3, 2 / 3])
        self.mq = np.quantile(X["r24"], [1 / 3, 2 / 3])
        base = Baseline().fit(X, y).p
        cells = self._cell(X)
        self.table = np.array([
            (np.bincount(y[cells == c].astype(int), minlength=3) + self.PRIOR * base)
            / ((cells == c).sum() + self.PRIOR) for c in range(9)])
        return self

    def predict(self, X):
        return self.table[self._cell(X)]


class Technical:
    """Логрегрессия. Сильно коррелирующие признаки (|r| > 0.9) отбрасываются на обучающем окне."""

    def fit(self, X, y):
        corr = X.corr().abs().to_numpy()
        keep = []
        for i in range(X.shape[1]):
            if all(not corr[i, j] > 0.9 for j in keep):
                keep.append(i)
        self.cols = [X.columns[i] for i in keep]
        self.sc = StandardScaler().fit(X[self.cols])
        self.m = LogisticRegression(C=0.02, max_iter=2000).fit(self.sc.transform(X[self.cols]), y)
        return self

    def predict(self, X):
        return _full(self.m.predict_proba(self.sc.transform(X[self.cols])), self.m.classes_)

    def explain(self, row, cls, top=4):
        """Вклады признаков в класс cls для одной строки."""
        z = self.sc.transform(row[self.cols])[0]
        idx = list(self.m.classes_).index(cls) if cls in self.m.classes_ else None
        if idx is None or len(self.m.classes_) < 3:
            return []
        contrib = self.m.coef_[idx] * z
        order = np.argsort(-np.abs(contrib))[:top]
        return [(self.cols[i], float(contrib[i])) for i in order]


class Boosting:
    def fit(self, X, y):
        self.m = HistGradientBoostingClassifier(
            max_depth=3, learning_rate=0.02, max_iter=100, min_samples_leaf=200,
            l2_regularization=2.0, early_stopping=False, random_state=7).fit(X, y)
        return self

    def predict(self, X):
        return _full(self.m.predict_proba(X), self.m.classes_)


MODELS = {"baseline": Baseline, "statistical": Statistical, "technical": Technical, "boosting": Boosting}
