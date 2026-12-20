from operations.analysis.updown_depth_filter import select, split, check


def order(at_entry=500, at_arrival=175):
    later = [[0.41, at_arrival]] if at_arrival is not None else None
    return dict(
        start=300,
        winner="up",
        rate=0.05,
        signal=dict(
            side="up",
            cap=0.41,
            offers=[[0.41, at_entry], [0.42, 1000]],
            arrivals={"200": later},
        ),
    )


def test_count_only_the_shares_at_the_original_cap_before_entry():
    e = order()
    assert select([e, order(499, 1000)], 500) == [e]
    assert select([order(501, None)], 500)
    assert check([e], (200,))["filtered"]["10"]["200"]["filled"] == 1
    assert check([e], (200,))["filtered"]["500"]["200"]["missed"] == 1


def test_each_ten_share_lot_consumes_depth_once_without_refill():
    z = split([order()], 50)
    assert z["orders_visible"] == 17 and z["partial"] == 1
    assert z["cost"] == 170 * (0.41 + 0.05 * 0.41 * 0.59)
    assert split([order(499)], 50)["signals"] == 0
    assert split([order(500, None)], 50)["unknown"] == 1
    assert split([order(500, 500)], 50)["full"] == 1
    assert split([order(500, 3)], 50)["zero"] == 1
