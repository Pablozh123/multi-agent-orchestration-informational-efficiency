import pytest

from operations.analysis.updown_size_inputs import live_signal, verify


def test_control_is_unchanged_by_extra_sampling_grid():
    d = dict(side="up", t=60000, pm_limit=0.40)
    f = dict(start=0, status="decision", signal=dict(t=60000, side="up", cap=0.4))
    verify(f, {"decision": d})
    with pytest.raises(ValueError):
        verify(f, {"decision": dict(d, side="down")})
    with pytest.raises(ValueError):
        verify(f, None)
    verify(dict(start=0, status="gap", signal=None), None)


def test_live_signal_uses_token_identity_and_receipt_session():
    market = dict(up="u", down="d", minimum=5)
    e = dict(decision=dict(t=60000, side="down", pm_limit=0.4))

    def q(p, session):
        return (4.12, p, session, None, 60000, [[p, 55]], None)

    tape = {
        60000: {"u": q(0.61, 1), "d": q(0.4, 1)},
        60150: {"d": q(0.38, 1)},
        60200: {"d": q(0.39, 2)},
    }
    d = live_signal(e, tape, market)
    assert d["offers"] == [[0.4, 55]]
    assert d["arrivals"]["150"] == [[0.38, 55]]
    assert d["arrivals"]["200"] is None
    assert "155" not in d["arrivals"]
    with pytest.raises(ValueError):
        live_signal(e, tape, dict(market, minimum=10))
