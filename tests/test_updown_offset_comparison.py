from operations.analysis.updown_offset_comparison import paired
from operations.analysis.updown_btc10_control import DELAYS


def test_common_signals_keep_misses_and_exclude_incomplete_arrivals():
    hit = dict(status="observed", cost_usd=3.7, fee_usd=0.1)
    same = dict.fromkeys(DELAYS, hit)
    decision = dict(t=60000, side="up")
    event = dict(
        start=300, decision=decision, settlement=dict(winner="Up"), max_cost_usd=3.7
    )
    orders = [
        dict(event, trials={**same, "500ms": dict(status="miss")}),
        dict(event, start=600, trials={**same, "1000ms": dict(status="unknown_pm")}),
        dict(start=1200, decision={"status": "no_pair"}),
    ]
    result = paired(orders)
    assert result["decisions"] == 1
    assert result["by_delay"]["200ms"] == {"observed": 1, "net_usd": 6.3}
    assert result["by_delay"]["500ms"] == {"observed": 0, "net_usd": 0}
    assert paired([])["decisions"] == 0
