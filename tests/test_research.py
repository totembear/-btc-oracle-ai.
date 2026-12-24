import numpy as np
from conftest import make

from research.methods import all_methods
from research.run import study


def test_methods_have_no_lookahead():
    df = make(1500)
    full, cut = all_methods(df), all_methods(df.iloc[:1000])
    for name in cut:
        assert np.array_equal(full[name].iloc[:1000], cut[name]), name


def test_nothing_confirmed_on_noise():
    r = study(make(6000, seed=11), "1h", 1)
    assert not any(x["confirmed"] for x in r["rows"])


def test_planted_pattern_is_found():
    r = study(make(8000, momentum=0.3, seed=12), "1h", 1)
    assert any(x["confirmed"] for x in r["rows"])
