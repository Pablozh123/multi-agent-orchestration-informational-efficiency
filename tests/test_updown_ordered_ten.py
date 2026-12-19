from operations.analysis.updown_ordered_ten import first_ordered


def books():
    p = dict(
        venue="pm",
        slug="p5",
        up="pu",
        down="pd",
        start=0,
        end=300,
        rate=0.05,
        strike=101,
        source="twap",
    )
    d = dict(
        p,
        venue="limitless",
        slug="l5",
        external_slug="p5",
        up="du",
        down="dd",
        delay_ms=250,
        strike=101,
        strike_text="100.999999999999",
    )
    side = (2.08, 0.2, 1, None, 1190, [[0.2, 15]])
    hedge = (7.105, 0.7, 2, 1050, 1190, [[0.7, 50]])
    quotes = dict(pu=side, pd=side, du=hedge, dd=hedge)
    return {50: quotes, 1200: quotes}, dict(pu=p, pd=p, du=d, dd=d)


def test_filter_before_selection_and_preserve_unknown_risk():
    tape, markets = books()
    seen = set()
    (a,) = first_ordered(tape, markets, seen)
    assert a["side"] == "down" and a["variant"] == "same"
    assert a["status"] == "unknown_pm" and a["adverse_usd"] < 0
    assert not first_ordered(tape, markets, seen)


def test_ordered_unequal_strikes_need_same_end_and_source():
    tape, markets = books()
    lm = markets["du"]
    lm.update(start=-600, strike=98, strike_text="98", external_slug="p15")
    (a,) = first_ordered(tape, markets, set())
    assert a["variant"] == "cross" and a["side"] == "down" and a["lm_market"] == "p15"
    lm.update(end=301)
    assert not first_ordered(tape, markets, set())
    lm.update(end=300, source="spot")
    assert not first_ordered(tape, markets, set())


def test_only_first_pair_per_shared_end_and_no_unpublished_strikes():
    tape, markets = books()
    p, d = markets["pu"], markets["du"]
    markets["xu"] = dict(p, up="xu", down="xd", start=-600, slug="p15")
    markets["yu"] = dict(d, up="yu", down="yd", start=-600, external_slug="p15")
    for quotes in tape.values():
        quotes.update(
            xu=quotes["pu"], xd=quotes["pd"], yu=quotes["du"], yd=quotes["dd"]
        )
    cases = first_ordered(tape, markets, set())
    assert len(cases) == 3
    assert [c["market"] for c in cases if c["variant"] == "cross"] == ["p5"]
    p["strike_at"] = 1100
    assert not any(c["market"] == "p5" for c in first_ordered(tape, markets, set()))
