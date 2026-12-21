from decimal import Decimal as D
from tape import economics, fill, case, at, to_ms
from detail import ms, rs, fair, load


def test_fee_and_limit():
    assert economics([(D(".54"), 200)], D(".05"), D(".67"))["net_usd"] == D("23.516")
    b = {"rate": D(".05"), "pay": D(".33")}
    q = dict(
        evidence="L2 snapshot plus absolute deltas, best bid/ask agree",
        levels=[(D(".40"), 199)],
    )
    assert fill(b, q) is None
    assert fill(b, dict(q, evidence=None)) is None
    q["levels"].append((D(".45"), 15))
    assert fill(b, q)["net_usd"] < 0
    assert fill(b, q)["shares"] == 200


def test_payout_and_inputs():
    assert len({m["conditionId"] for m in ms}) == len(ms)
    assert all(m["conditionId"] in rs for m in ms if m["closed"])
    assert len(fair) == 20
    for m in fair:
        r = rs[m["conditionId"]]
        assert (
            r["status"] == "resolved"
            and sum(r["payouts"]) == 1000000
            and min(r["payouts"]) > 0
        )
        assert m["secondsDelay"] == 1 and m["feeSchedule"]["rate"] == 0.05
        assert m["feeSchedule"]["exponent"] == 1
        d = load(m["conditionId"] + ".json")
        assert all(t["timestamp"] * 1000 < to_ms(r["resolved_at"]) for t in d["trades"])


def test_books():
    a, b = case("pop4", 18, [5, 6])
    assert a["pay"] + b["pay"] == 1
    assert at(a, 0) is None
    t = to_ms("2026-12-18T06:22:09.962Z")
    assert at(b, t - 1)["ms"] < t
    q = at(b, t + 1000)
    assert q["ask"] == D(".54") and q["ask_size"] >= 200
    assert fill(b, q)["net_usd"] == D("23.516")
    assert at(a, t + 1000)["bid"] + q["ask"] == 1


def test_contract_lifecycle():
    from evaluate import evidence

    report = evidence()
    assert report["first_new"] > report["last_old"]
    assert report["later_old"] == 0
    assert len(report["cases"]) == 20
    assert all(x["trade_count"] or x["vwap_first"] is None for x in report["cases"])


def test_trigger_and_opposite_side():
    from sensitivity import results

    a = results()
    pop, noce = a["antalya"]
    assert pop["strict"][5]["net_200"] == D("-32.496")
    assert noce["strict"][5]["net_200"] == D("25.509")
    assert noce["strict"][5]["break_even"] == D("0.542455")
    assert noce["strict"][5]["net_at_50c"] == D("-8.491")
    assert noce["strict"][1] is None
    assert pop["profitable_legs"] == 0
    assert all(row["at_least_200_at_same_ms"] == 0 for row in a["blumenau"])
