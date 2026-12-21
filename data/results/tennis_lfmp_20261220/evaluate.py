"""Research snapshot, 20 Dec. Data API executions and order-book operations have different clocks."""

from collections import Counter
from decimal import Decimal as D
from statistics import median
import json
import re
from detail import ms, rs, fair, load, ROOT
from tape import economics, fill, case, at, to_ms, zurich


def frac(value):
    return D(str(value))


def fair_rule(m):
    return "last fair market price" in " ".join(m["description"].lower().split())


def frac0(t):
    p = frac(t["price"])
    return p if t["outcome_index"] == 0 else 1 - p


def payout(m):
    r = rs[m["conditionId"]]
    if r["status"] != "resolved" or sum(r["payouts"]) != 1000000:
        raise ValueError("payout")
    v = [D(x) / 1000000 for x in r["payouts"]]
    if [frac(a) for a in json.loads(m["outcomePrices"])] != v:
        raise ValueError("price mismatch")
    return v


def evidence():
    new = [m for m in ms if fair_rule(m)]
    old = [m for m in ms if not fair_rule(m)]
    assert all("50-50" in m["description"] for m in old)
    first = min(to_ms(m["createdAt"]) for m in new)
    last = max(to_ms(m["createdAt"]) for m in old)
    out = dict(
        n=len(ms),
        new=len(new),
        old=len(old),
        first_new=zurich(first),
        last_old=zurich(last),
        later_old=sum(to_ms(m["createdAt"]) >= first for m in old),
        created_after_14=Counter(
            m["slug"].split("-")[0] for m in new if m["createdAt"] >= "2026-12-15"
        ),
        first_per_tour={
            k: zurich(
                min(to_ms(m["createdAt"]) for m in new if m["slug"].startswith(k + "-"))
            )
            for k in ("atp", "wta", "utr", "itf")
        },
        new_closed=sum(m["closed"] for m in new),
        resolved=len(rs),
    )
    partial = [m for m in new if m["closed"] and min(payout(m)) > 0]
    assert {m["conditionId"] for m in partial} == {m["conditionId"] for m in fair}
    rows = []
    for m in sorted(
        partial, key=lambda m: rs[m["conditionId"]]["resolved_at"], reverse=True
    ):
        key = m["conditionId"]
        pay = payout(m)
        detail = load(key + ".json")
        tx = sorted(detail["trades"], key=lambda t: t["timestamp"])
        h = sorted(
            (p for p in detail["histories"][0] if p.get("resolution_seconds") != 0),
            key=lambda z: z["timestamp"],
        )
        size = sum(frac(t["size"]) for t in tx)
        prices = [frac0(t) for t in tx]
        last = set(frac0(t) for t in tx if t["timestamp"] == tx[-1]["timestamp"])
        row = dict(
            slug=m["slug"],
            match=m["title"],
            condition=key,
            pay=pay,
            scheduled=zurich(to_ms(m["gameStartTime"])),
            settled=zurich(to_ms(rs[key]["resolved_at"])),
            trade_count=len(tx),
            last_first=sorted(last),
            vwap_first=(
                sum(frac0(t) * frac(t["size"]) for t in tx) / size if size else None
            ),
            price_sample_last=h[-1]["price"] if h else None,
            price_sample_time=zurich(h[-1]["timestamp"] * 1000) if h else None,
            last_match_cent=any(abs(x - pay[0]) <= D(".005") for x in last)
            if last
            else None,
            px_range=[min(prices), max(prices)] if tx else None,
        )
        rows.append(row)
    out.update(
        cases=rows,
        halves=sum(x["pay"][0] == D(".5") for x in rows),
        no_trades=sum(not x["trade_count"] for x in rows),
        trades=sum(x["trade_count"] for x in rows),
        exact_last_cent=sum(bool(x["last_match_cent"]) for x in rows),
        vwap_cent=sum(
            abs(x["vwap_first"] - x["pay"][0]) <= D(".005")
            for x in rows
            if x["trade_count"]
        ),
        sample_cent=sum(
            abs(frac(x["price_sample_last"]) - x["pay"][0]) <= D(".005")
            for x in rows
            if x["price_sample_last"] is not None
        ),
    )
    return out


def point(b, t):
    q = at(b, t)
    if not q:
        return None
    f = fill(b, q)
    return dict(
        at=zurich(t),
        last=zurich(q["ms"]),
        snapshot=zurich(q["snapshot_ms"]) if q["snapshot_ms"] else None,
        bid=q["bid"],
        ask=q["ask"],
        size=q["ask_size"],
        age_ms=t - q["ms"],
        net_200=f["net_usd"] if f else None,
        block_cost=f["cost_usd"] if f else None,
        fee=f["fee_usd"] if f else None,
        net_5=q["minimum_order"]["net_usd"] if q["minimum_order"] else None,
    )


def windows(b, t):
    # Conservative diagnostic. Assume only the top ask, not queue priority.
    # Expire at next state change, 15 seconds or end of the observed series.
    intervals = []
    for a, n in zip(b["q"], b["q"][1:]):
        start = max(a["ms"], t)
        end = min(a["ms"] + 15000, n["ms"])
        if end <= start or not a["ask_size"] or a["ask_size"] < 200:
            continue
        net = fill(b, a)
        if not net or net["net_usd"] <= 0:
            continue
        if intervals and intervals[-1][1] == start:
            intervals[-1][1] = end
        else:
            intervals.append([start, end])
    return dict(
        n=len(intervals),
        observed_s=sum(z - a for a, z in intervals) / 1000,
        first=[zurich(v) for v in intervals[0]] if intervals else None,
        last=[zurich(v) for v in intervals[-1]] if intervals else None,
        longest=[zurich(v) for v in max(intervals, key=lambda p: p[1] - p[0])]
        if intervals
        else None,
    )


def analyze(cfg, anchor):
    books = case(*cfg)
    (m,) = [m for m in fair if cfg[0] in m["slug"]]
    d = load(m["conditionId"] + ".json")
    h = [
        p
        for p in d["histories"][0]
        if p.get("resolution_seconds") != 0
        and anchor - 1800000 <= p["timestamp"] * 1000 < anchor - 60000
    ]
    out = dict(
        slug=m["slug"],
        anchor=zurich(anchor),
        pre_sample_median=median(p["price"] for p in h),
        pre_sample_n=len(h),
        sides=[],
    )
    for i, b in enumerate(books):
        buys = [
            t
            for t in d["trades"]
            if t["side"] == "BUY"
            and t["outcome_index"] == i
            and t["timestamp"] * 1000 >= anchor
        ]
        buys.sort(key=lambda t: t["timestamp"])
        trades = [
            r
            for r in b["t"]
            if r["event_type"] == "last_trade_price"
            and r["side"] == "BUY"
            and r["_ms"] >= anchor
        ]
        first = trades[0]["_ms"] if trades else None
        # Individual websocket prices, grouped API rows may contain multiple levels.
        fills = []
        for r in trades:
            x = economics([(D(r["price"]), D(r["size"]))], b["rate"], b["pay"])
            fills.append(dict(stamp=zurich(r["_ms"]), price=D(r["price"]), **x))
        q0 = at(b, anchor - 1)
        changes = [
            q
            for q in b["q"]
            if q["ms"] >= anchor and (q["ask"], q["bid"]) != (q0["ask"], q0["bid"])
        ]
        rows = []
        for dt in [0, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900]:
            detected = anchor + dt * 1000
            arrive = detected + m["secondsDelay"] * 1000
            prev = point(b, detected)
            post = point(b, arrive)

            def valid(x):
                return (
                    x
                    and x["age_ms"] <= 15000
                    and x["net_200"] is not None
                    and x["net_200"] > 0
                    and x["size"] >= 200
                    and x["bid"]
                    and x["ask"]
                )

            ok = bool(valid(prev) and valid(post) and post["ask"] <= prev["ask"])
            rows.append(dict(delay_s=dt, decision=prev, arrival=post, top_available=ok))
        out["sides"].append(
            dict(
                name=b["name"],
                pay=b["pay"],
                before=point(b, anchor - 1),
                change_ms=changes[0]["ms"] - anchor if changes else None,
                first_buy_ms=first - anchor if first else None,
                first_buy=point(b, first) if first else None,
                just_before_buy=point(b, first - 1) if first else None,
                api_buy_rows=len(buys),
                api_buy_shares=sum(frac(t["size"]) for t in buys),
                ws_buy_shares=sum(x["shares"] for x in fills),
                ws_buy_levels=len(fills),
                ws_net_if_held=sum(x["net_usd"] for x in fills),
                last_buy=fills[-1] if fills else None,
                first_buy_legs=fills[:2],
                windows=windows(b, anchor),
                sensitivity=rows,
            )
        )
    return out


def num(x):
    if isinstance(x, D):
        return float(x)
    raise TypeError(type(x))


if __name__ == "__main__":
    result = evidence()
    data = (ROOT / "tdi-ribeiro.html").read_text(encoding="utf8")
    ts = re.findall(r"\$D(2026-12-17T[0-9:.]+Z)", data)
    assert len(set(ts)) == 1
    ribe = to_ms(ts[0])
    k = load("KXITFMATCH-26DEC18POPNOC-POP.json")
    pop = min(
        to_ms(t["created_time"])
        for t in k
        if t["created_time"] >= "2026-12-18T06:00"
        and frac(t["yes_price_dollars"]) >= D(".40")
    )
    result["antalya"] = analyze(("pop4", 18, [5, 6]), pop)
    result["blumenau"] = analyze(("ribezor", 17, [19, 20]), ribe)
    result["kalshi"] = load("kalshi.json")
    (ROOT / "audit.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False, default=num) + "\n",
        encoding="utf8",
    )
    print(
        {
            k: v
            for k, v in result.items()
            if k not in ("cases", "blumenau", "antalya", "kalshi")
        }
    )
    for city in ("antalya", "blumenau"):
        a = result[city]
        print(city, a["anchor"], a["pre_sample_median"])
        for b in a["sides"]:
            print(
                b["name"],
                b["first_buy_ms"],
                b["change_ms"],
                b["api_buy_shares"],
                b["ws_buy_shares"],
                b["ws_net_if_held"],
                b["windows"],
            )
            print(
                [
                    (
                        r["delay_s"],
                        r["arrival"]["ask"],
                        round(r["arrival"]["net_200"], 2),
                    )
                    for r in b["sensitivity"]
                    if r["top_available"]
                ]
            )
