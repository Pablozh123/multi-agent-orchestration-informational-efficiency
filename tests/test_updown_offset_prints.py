import pytest

from operations.analysis.updown_offset_prints import (
    classify,
    contrast,
    inspect,
    orientation,
    Trade,
)

S = 1787011500
T = S * 1_000_000
SLUG = f"btc-updown-5m-{S}"


def trade(delta=30000, outcome="yes", side="BUY", price=0.7, size=10, lag=7000):
    return Trade(T + delta, T + delta + lag, outcome, side, price, size)


def test_both_outcomes_and_both_directions_on_affirmative_book():
    for outcome, side, p in [
        ("yes", "BUY", 0.70),
        ("yes", "SELL", 0.67),
        ("no", "BUY", 0.33),
        ("no", "SELL", 0.30),
    ]:
        assert classify(0.67, 0.70, trade(outcome=outcome, side=side, price=p)) == "yes"
    assert classify(0.67, 0.70, trade(price=0.33)) == "inverted"
    assert classify(0.67, 0.70, trade(price=0.71)) == "yes"
    assert classify(0.67, 0.70, trade(price=0.55)) == "neither"
    assert classify(0.46, 0.54, trade()) == "ambiguous"
    assert classify(0.70, 0.70, trade()) == "invalid"


def test_previous_book_never_uses_same_timestamp_future_or_old_quotes():
    quotes = [(T + 1000, T + 2000, 0.69, 0.7), (T + 21000, T + 30000, 0.30, 0.33)]
    events = [trade(), trade(30001), trade(122000), trade(55000000)]
    got = contrast(S, quotes, events)
    assert got == [("yes", "yes"), ("yes", "inverted"), ("yes", "stale")]
    assert contrast(S, [(T + 2000, T + 1000, 0.69, 0.7)], [trade()]) == [
        ("yes", "stale")
    ]
    assert contrast(S, quotes, [trade(54999999)]) == []
    assert contrast(S, [], [trade()]) == [("yes", "stale")]


def test_first_eligible_trade_per_outcome_per_market():
    sample = {
        S: [
            ("no", "stale"),
            ("no", "ambiguous"),
            ("no", "inverted"),
            ("yes", "yes"),
            ("yes", "inverted"),
        ],
        S + 300: [("yes", "neither")],
    }
    stats = orientation(sample)
    assert stats["yes"]["first"] == {"yes": 1, "neither": 1}
    assert stats["no"]["first"] == {"inverted": 1}
    assert stats["yes"]["counts"]["inverted"] == 1
    assert stats["yes"]["first_aligned_pct"] == 50


def control():
    return dict(
        start=S,
        minutes=5,
        decision=dict(side="down", market=SLUG, pm_limit=0.31, t=S * 1000 + 60000),
        trials={"200ms": dict(status="observed")},
    )


def test_confirmation_requires_one_buy_of_the_selected_token_at_limit_or_better():
    due = 60200000
    rejects = [
        trade(due - 1, "no", price=0.3),
        trade(due + 2000001, "no", price=0.3),
        trade(due, "yes", price=0.3),
        trade(due, "no", side="SELL", price=0.30),
        trade(due + 50, "no", price=0.311),
        trade(due + 200, "no", price=0.3, size=6),
        trade(due + 400, "no", price=0.3, size=6),
    ]
    assert not inspect(control(), rejects)["reported"]
    late = trade(due, "no", price=0.31, lag=100001)
    result = inspect(control(), rejects + [late])
    assert result["reported"] and not result["fresh"]
    match = trade(due + 2000000, "no", price=0.31)
    result = inspect(control(), [match])
    assert result["fresh"] and not result["both_in_window"]
    assert inspect(control(), [trade(due + 8000, "no", price=0.30)])["both_in_window"]


def test_missing_market_mismatch_and_invalid_direction():
    for bad in (dict(side="yes"), dict(market="unrelated"), dict(t=S * 1000 + 62000)):
        item = control()
        item["decision"].update(bad)
        with pytest.raises(ValueError):
            inspect(item, [])


def test_all_observed_events_are_in_denominator_even_without_prints():
    from operations.analysis.updown_offset_prints import corroborate

    events = [
        control(),
        control(),
        dict(start=S + 900, minutes=5, decision={"status": "no_pair"}),
    ]
    events[1]["start"] += 300
    events[1]["decision"].update(
        t=(S + 300) * 1000 + 60000, market=f"btc-updown-5m-{S + 300}"
    )
    prints = {S: [trade(60201000, "no", price=0.30)] * 2}
    result = corroborate(events, prints)
    assert result["observed"] == 2 and result["reported"] == 1
    assert result["reported_pct"] == 50
    assert result["without_prints"] == 1
    with pytest.raises(ValueError, match="duplicate"):
        corroborate([control(), control()], prints)


def test_control_universe_and_revision_are_bound_to_input_books():
    from operations.analysis.updown_offset_prints import (
        verify_control,
        STARTS,
        REVISION,
    )

    events = [control()]
    expected = {"l2/x": "abc", "trades/x": "xyz"}
    excluded = {str(s): "missing" for s in STARTS if s != S}
    report = dict(
        events=events,
        hashes={"l2/x": "abc"},
        excluded=excluded,
        revision=REVISION,
        planned=len(STARTS),
    )
    assert verify_control(report, expected) == events
    for bad in (
        dict(hashes={"l2/x": "changed"}),
        dict(revision="old"),
        dict(excluded={}),
        dict(excluded={**excluded, str(S): "duplicate"}),
    ):
        with pytest.raises(ValueError):
            verify_control(dict(report, **bad), expected)


def test_parquet_alignment_filters_joint_starts_but_keeps_submillisecond_order(
    tmp_path,
):
    import pyarrow as pa
    import pyarrow.parquet as pq
    from operations.analysis.updown_offset_prints import open_read, load_day, match_day

    def save(path, rows):
        data = pa.Table.from_pylist(rows)
        for key in ["timestamp", "local_timestamp"]:
            data = data.set_column(
                data.schema.get_field_index(key), key, data[key].cast("timestamp[us]")
            )
        pq.write_table(data, path)

    trade_path = tmp_path / "trade.parquet"
    book_path = tmp_path / "book.parquet"
    sample = dict(
        market_slug=SLUG,
        event_type="last_trade_price",
        timestamp=T + 7500,
        local_timestamp=T + 9900,
        side="BUY",
        outcome="yes",
        price=0.70,
        size=10,
    )
    save(
        trade_path,
        [
            sample,
            dict(
                sample,
                market_slug=f"btc-updown-5m-{S - 300}",
                timestamp=T - 300000000 + 150,
            ),
        ],
    )
    q = dict(
        market_slug=SLUG,
        event_type="book",
        timestamp=T + 2000,
        local_timestamp=T + 7499,
        ask_prices=[0.75, 0.70],
        bid_prices=[0.50, 0.67],
        best_bid=0.67,
        best_ask=0.70,
    )
    save(
        book_path,
        [
            q,
            dict(q, event_type="price_change"),
            dict(
                q,
                event_type="price_change",
                local_timestamp=T + 7500,
                best_bid=0.30,
                best_ask=0.32,
            ),
        ],
    )
    with open_read() as db:
        trades = load_day(db, trade_path, {S, S - 300})
        assert set(trades) == {S}
        for kind in ["book", "price_change"]:
            assert match_day(db, book_path, kind, trades) == {S: [("yes", "yes")]}
