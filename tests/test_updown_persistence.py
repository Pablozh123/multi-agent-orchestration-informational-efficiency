from operations.analysis.updown_persistence import Quote, assess


def books():
    return (
        [Quote(t, t - 20, 22) for t in (0, 250, 650, 1000, 1250, 1450, 1750, 2450)],
        [Quote(t, t - 100, 25) for t in (0, 250, 650, 1000, 1250, 1750, 2450)],
    )


def test_wait_for_request_and_then_reapply_both_delays():
    pm, dex = books()
    result = assess(pm, dex, 300)
    assert result["decision_ms"] == 1250
    assert result["dex_confirmed_ms"] == 1750
    assert result["pm_arrival_ms"] == 1450
    assert result["status"] == "pair" and result["net"] == 3
    assert result["independent_positive"] == 6


def test_no_retry_after_temporary_loss_of_depth():
    pm, dex = books()
    pm.insert(1, Quote(100, 85, None))
    result = assess(pm, dex, 300)
    assert result["first_break_ms"] == 100 and result["status"] == "lost"
    assert result["independent_positive"] == 0


def test_no_future_pm_or_early_rest():
    pm, dex = books()
    pm[5] = Quote(1451, 1430, 20)
    assert assess(pm, dex, 300)["status"] == "unknown"
    pm, dex = books()
    assert assess(pm, dex[:5], 300)["status"] == "unknown"
    assert assess(pm, dex, 550)["status"] == "pair"
    assert assess(pm, dex, 550)["dex_confirmed_ms"] == 2450


def test_single_leg_charged_in_full():
    pm, dex = books()
    dex[5] = Quote(1750, 1650, None)
    r = assess(pm, dex, 300)
    assert r["status"] == "pm_only" and r["net"] == -22


def test_stale_pm_at_decision_does_not_launch():
    pm, dex = books()
    pm[4] = Quote(1250, 1050, 21)
    assert assess(pm, dex, 300)["status"] == "unconfirmed"


def test_network_stress_does_not_change_selection():
    pm, dex = books()
    dex[6] = Quote(2450, 2350, None)
    base = assess(pm, dex, 300)
    slow = assess(pm, dex, 600, pm_delay=500)
    assert base["decision_ms"] == slow["decision_ms"] == 1250
    assert base["net"] == 3 and slow["net"] == -22
    assert slow["pm_arrival_ms"] == 1750


def test_no_later_retry_for_slow_dex_response():
    pm, dex = books()
    dex.insert(4, Quote(1600, 1000, 25))
    dex[5] = Quote(1700, 1601, 25)
    assert assess(pm, dex, 300)["status"] == "unconfirmed"


def test_pm_first_waits_for_ack_and_bounds_orphan():
    pm, dex = books()
    result = assess(pm, dex, 300, ack_ms=250)
    assert result["dex_confirmed_ms"] == 2450 and result["status"] == "pair"
    result = assess(pm, dex[:-1], 300, ack_ms=250)
    assert result["status"] == "unknown" and result["pm_cost"] == 22
    pm[5] = Quote(1450, 1420, None)
    assert assess(pm, dex, 300, ack_ms=250)["status"] == "miss"


def test_payout_uses_the_replayed_quantity():
    pm, dex = books()
    assert assess(pm, dex, 300, size=100)["net"] == 53
    assert assess(pm, dex, 300, size=10)["status"] == "unconfirmed"


def test_repriced_below_minimum_keeps_uncertainty_for_both_sequences():
    pm, dex = books()
    pm[5] = Quote(1450, 1420, None, below_minimum=True)
    for ack in (None, 250):
        r = assess(pm, dex, 300, ack_ms=ack)
        assert r["status"] == "unknown" and r["net"] is None


def test_partial_cover_keeps_the_full_fill_stress_separate():
    pm, dex = books()
    dex[5] = Quote(1750, 1650, None, (41.5, 19.0))
    check = assess(pm, dex, 300)
    assert check["net"] == -22
    assert check["partial"]["if_pm_wins"] == 9
    assert check["partial"]["if_dex_wins"] == 0.5
    assert check["partial"]["uncovered"] == 8.5
    pm[5] = Quote(1450, 1420, None)
    orphan = assess(pm, dex, 300)
    assert orphan["status"] == "partial_dex_only" and orphan["net"] == -19
