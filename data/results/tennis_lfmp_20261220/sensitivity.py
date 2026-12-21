"""Checks on displayed depth, actual trades and trigger timing. No prediction of LFMP."""

import json
from decimal import Decimal as D
from collections import Counter
from detail import ms, fair, load, ROOT
from tape import at, case, to_ms, zurich, fill
from evaluate import num


def robust(book, a, limit):
    return bool(
        a
        and a["bid"]
        and a["ask"]
        and a["ask"] <= limit
        and a["ask_size"]
        and a["ask_size"] >= 200
        and fill(book, a)
    )


def sensitivity(book, t):
    # Fix limit when deciding. Require the same or better price for the whole second.
    q = at(book, t)
    if not q or not q["ask"] or t - q["ms"] > 15000 or not robust(book, q, q["ask"]):
        return None
    changes = [z for z in book["q"] if t < z["ms"] <= t + 1000]
    if not all(robust(book, z, q["ask"]) for z in changes):
        return None
    arrival = at(book, t + 1000)
    if t + 1000 - arrival["ms"] > 15000:
        return None
    p = arrival["ask"]
    net = fill(book, arrival)
    f = net["fee_usd"]
    return dict(
        time=zurich(t + 1000),
        limit=q["ask"],
        ask=p,
        ask_size=arrival["ask_size"],
        net_200=net["net_usd"],
        fee=f,
        break_even=p + f / 200,
        net_at_60c=200 * (D(".6") - p) - f,
        net_at_50c=200 * (D(".5") - p) - f,
    )


def results():
    a = load("audit.json")
    switched = [m for m in ms if "last fair market price" in m["description"].lower()]
    assert all(
        "if the match does not begin due to a walkover, withdrawal, or cancellation, this market will resolve to the last fair market price."
        in " ".join(m["description"].lower().split())
        for m in switched
    )
    assert all(t["condition"] in {m["conditionId"] for m in fair} for t in a["cases"])
    out = dict(
        tours=Counter(m["slug"].split("-")[0] for m in switched),
        events=sum(load(f.name)["n"] for f in ROOT.glob("gamma-*.json")),
        dates=[
            load("gamma-true-000.json")["observed"],
            load("gamma-false-004.json")["observed"],
        ],
    )
    for key, cfg in (
        ("antalya", ("pop4", 18, [5, 6])),
        ("blumenau", ("ribezor", 17, [19, 20])),
    ):
        sides = case(*cfg)
        zero = to_ms(a[key]["anchor"])
        out[key] = []
        for b, before in zip(sides, a[key]["sides"]):
            assert before["ws_buy_shares"] == before["api_buy_shares"]
            trades = [
                x
                for x in b["t"]
                if x["_ms"] >= zero
                and x["event_type"] == "last_trade_price"
                and x["side"] == "BUY"
            ]
            profitable = [
                x
                for x in trades
                if D(x["price"]) + b["rate"] * D(x["price"]) * (1 - D(x["price"]))
                < b["pay"]
            ]
            old = [r for r in trades if D(r["price"]) <= D(".48")]
            price_legs = Counter()
            for r in trades:
                price_legs[r["_ms"]] += D(r["size"])
            big = [k for k, v in price_legs.items() if v >= 200]
            strong = {
                dt: sensitivity(b, zero + dt * 1000)
                for dt in [0, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900]
            }
            out[key].append(
                dict(
                    side=b["name"],
                    all_legs=len(trades),
                    profitable_legs=len(profitable),
                    old_limit_legs=len(old),
                    old_limit_shares=sum(D(x["size"]) for x in old),
                    old_limit_net=sum(
                        D(x["size"])
                        * (
                            b["pay"]
                            - D(x["price"])
                            - b["rate"] * D(x["price"]) * (1 - D(x["price"]))
                        )
                        for x in old
                    ),
                    at_least_200_at_same_ms=len(big),
                    last_large=zurich(big[-1]) if big else None,
                    first_positive=zurich(profitable[0]["_ms"]) if profitable else None,
                    last_positive=zurich(profitable[-1]["_ms"]) if profitable else None,
                    strict=strong,
                )
            )
    return out


if __name__ == "__main__":
    out = results()
    (ROOT / "sensitivity.json").write_text(
        json.dumps(out, indent=2, default=num, ensure_ascii=False) + "\n",
        encoding="utf8",
    )
    for k in ("antalya", "blumenau"):
        for b in out[k]:
            print({x: v for x, v in b.items() if x != "strict"})
            print(
                [
                    (x, y["ask"], y["net_200"])
                    for x, y in b["strict"].items()
                    if y and y["net_200"] > 0
                ]
            )
