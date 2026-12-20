from datetime import date

import pytest
from archive import at
from observations import bounds, prices, temp


def test_temperature():
    assert temp("SPECI KSFO 221200Z 20/11 RMK T01950110") is None
    assert temp("KSFO 221200Z 20/11 RMK T01950110") == 67
    assert temp("METAR KSEA 220053Z M22/M24 RMK T12251240") == -8
    assert temp("KSEA 220053Z M01/M03 RMK T122512400") == 30
    assert temp("KSEA 220053Z 20/11") == 68
    assert temp("KSEA 220053Z 10SM A3000") is None
    assert temp("KSEA 220053Z 20/11 RMK T01950110 MADISHF") is None


def test_cutoff():
    d = date(2026, 12, 3)
    assert at(d).hour == 19 and at(date(2026, 10, 28)).hour == 18
    t = int(at(d).timestamp())
    window = [
        dict(timestamp=t - 300, price=0.21, resolution_seconds=300),
        dict(timestamp=t - 300, price=1, resolution_seconds=0),
        dict(timestamp=t, price=0.8, resolution_seconds=300),
    ]
    assert prices(window, d) == (0.21, None, None)
    assert bounds("42-43°F") == (42, 43)
    assert bounds("44°F or higher") == (44, 999)
    assert bounds("41°F or below") == (-999, 41)
    with pytest.raises(ValueError):
        bounds("42")


def test_translation_and_stationary():
    import numpy as np
    from clouds import motion

    rng = np.random.default_rng(4)
    a = rng.integers(0, 2, size=(61, 61)).astype(float)
    m = motion([a, np.roll(a, (-1, 2), (0, 1)), np.roll(a, (-2, 4), (0, 1))])
    assert m["east_cells"] == 2 and m["north_cells"] == 1 and m["gain"] > 0
    z = motion([np.ones_like(a)] * 3)
    assert z["gain"] == 0 and z["incoming"] == 0 and z["bearing"] is None


def test_direction():
    import numpy as np
    from clouds import motion

    a = np.zeros((61, 61))
    a[18:35, 8:22] = 1
    shift = [np.roll(a, i * 2, 1) for i in range(3)]
    m = motion(shift)
    assert m["here"] == 0 and m["advected"] == 1 and m["reversed_cover"] == 0


def test_no_holdout_leak():
    import numpy as np
    import pandas as pd
    from score import fit_predict

    x = pd.DataFrame(
        {
            "a": [0, 1, 0, 1, 1, 0],
            "y": [0, 1, 0, 0, 1, 1],
            "price": [0.2, 0.3, 0.3, 0.6, 0.8, 0.2],
        }
    )
    p = fit_predict(x, x, ["a"], "y", True)
    other = x.assign(y=1 - x.y)
    assert np.allclose(fit_predict(x, other, ["a"], "y", True), p)
    other.loc[5, "a"] = 1e5
    assert np.allclose(fit_predict(x, other, ["a"], "y", True)[:5], p[:5])


def test_sample_and_clocks():
    import pandas as pd
    from archive import ROOT

    t = pd.read_csv(ROOT / "results.csv")
    assert len(t) == 43 and t.day.nunique() == 23 and set(t.s) == {"SEA", "SFO"}
    assert t.awc.eq(1).all() and t.margin_s.min() > 0 and t.early_n.eq(11).all()
    assert t.next_min.min() > 685 and t.next_receipt.min() > 0 and t.hf_min.max() <= 675
    assert t.next_cor.sum() == 0 and t.check.min() == 1
    assert not (t.y.astype(bool) & t.breach.astype(bool)).any()
    assert t.fee.eq(0.01).all()
    assert t.min_size.eq(5).all()
    scans = pd.read_csv(ROOT / "scans.csv")
    assert len(scans) == 188 and scans[scans.minute != 51].lead_s.min() > 300
    assert scans[scans.minute == 51].lead_s.max() < 0


def test_book_comparison():
    import pandas as pd
    from archive import ROOT

    b = pd.read_csv(ROOT / "orders.csv", dtype={"anchor": str}).query("anchor=='0'")
    m = b[b.model == "p_move"]
    i = b[b.model == "p_single"]
    assert len(m) == 8 and len(i) == 7
    assert len(m[m.gap_price < 0]) == 3
    assert set(m.condition) - set(i.condition) == set(
        m[(m.day == "2026-12-02") & (m.s == "SEA")].condition
    )
    assert (m[m.gap_price < 0].net.sum()) == pytest.approx(-1.20015)
