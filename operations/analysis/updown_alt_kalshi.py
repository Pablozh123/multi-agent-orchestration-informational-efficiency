"""Kalshi BTC event depth and archived settlement comparison. No user or order channels."""

import json
import re
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime, timezone
from decimal import ROUND_CEILING, Decimal
from statistics import median

import requests

from operations.analysis import updown_history as hist
from operations.analysis import updown_week as week
from operations.collectors.updown_clock import calibrate
from operations.collectors.updown_outfox import ROOT, clock_check, clock_probe
from operations.pipeline.kalshi_client import BASIS_URL

TICKER = r"KXBTC15M-[0-9]{2}[A-Z]{3}[0-9]{6}-[0-9]{2}"


def kalshi_get(get: Callable, path: str, params: dict | None = None) -> dict:
    if path not in ("/series/KXBTC15M", "/markets") and not re.fullmatch(
        f"/markets/{TICKER}/orderbook", path
    ):
        raise ValueError("unsupported endpoint")
    r = get(BASIS_URL + path, params=params, timeout=(3, 6), allow_redirects=False)
    if r.status_code != 200 or len(r.content) > 2_000_000:
        raise ValueError("invalid Kalshi response")
    return json.loads(r.content)


def kalshi_market(m: dict) -> dict:
    start, end = [hist.ms(m[k]) // 1000 for k in ("open_time", "close_time")]
    strike = float(m["floor_strike"])
    if (
        not re.fullmatch(TICKER, m["ticker"])
        or m["strike_type"] != "greater_or_equal"
        or end - start != 900
        or start % 900 != 0
        or not 0 < strike < 1e8
        or "sixty seconds of CF Benchmarks' BRTI" not in m["rules_primary"]
        or "nearest 2 decimal places" not in m["rules_secondary"]
    ):
        raise ValueError("different benchmark or terms")
    d = dict(ticker=m["ticker"], start=start, end=end, strike=strike)
    if m["status"] == "finalized":
        close = float(m["expiration_value"])
        if not 0 < close < 1e8 or m["result"] != ("yes" if close >= strike else "no"):
            raise ValueError("result mismatch")
        d.update(close=close, winner="Up" if close >= strike else "Down")
    elif m["status"] != "active":
        raise ValueError("not settled or trading")
    return d


def kalshi_asks(book: dict) -> list:
    sides = []
    for token in ("no_dollars", "yes_dollars"):
        levels = book["orderbook_fp"][token] or []
        prices = [[round(1 - float(p), 4), float(q)] for p, q in reversed(levels)]
        if (
            len(prices) > 8
            or any(not 0 < p < 1 or not 0 < q < 1e10 for p, q in prices)
            or any(a[0] >= b[0] for a, b in zip(prices, prices[1:]))
        ):
            raise ValueError("invalid price ladder")
        sides.append(prices)
    if all(sides) and round(sides[0][0][0] + sides[1][0][0], 4) <= 1:
        raise ValueError("locked book")
    return sides


def kalshi_cost(levels: list) -> float | None:
    """Assume one execution per level. Smaller fills can entail additional rounding."""
    remaining = Decimal(10)
    paid = Decimal(0)
    for p, q in levels:
        take = min(remaining, Decimal(str(q)))
        price = Decimal(str(p))
        amount = take * price * (1 + Decimal("0.07") * (1 - price))
        paid += amount.quantize(Decimal(".0001"), rounding=ROUND_CEILING)
        remaining -= take
        if not remaining:
            return float(paid)
    return None


def kalshi_capture() -> None:
    ROOT.mkdir(exist_ok=True, parents=True)
    with requests.Session() as session:
        session.trust_env = False
        get = session.get
        series = kalshi_get(get, "/series/KXBTC15M")["series"]
        if series["fee_type"] != "quadratic" or series["fee_multiplier"] != 1:
            raise ValueError("recheck fees")
        time.sleep(0.3)
        five = kalshi_get(
            get, "/markets", dict(series_ticker="KXBTC5M", status="open", limit=5)
        )
        history = {}
        cursor = ""
        for _ in range(20):
            time.sleep(0.4)
            res = kalshi_get(
                get,
                "/markets",
                dict(
                    series_ticker="KXBTC15M",
                    status="settled",
                    cursor=cursor,
                    min_close_ts=week.START + 1,
                    max_close_ts=hist.END,
                    limit=50,
                ),
            )
            for row in res["markets"]:
                d = kalshi_market(row)
                if (
                    not week.START <= d["start"] < hist.END
                    or d["start"] in history
                    or "winner" not in d
                ):
                    raise ValueError("unexpected settlement")
                history[d["start"]] = d
            cursor = res.get("cursor")
            if not cursor:
                break
        raw = dict(
            markets=history,
            open5m=len(five["markets"]),
            fee_multiplier=series["fee_multiplier"],
            fee_type=series["fee_type"],
            terms=series["contract_terms_url"],
        )
        (ROOT / "kalshi_history.json").write_text(json.dumps(raw, allow_nan=False))
        print("settled", len(history), flush=True)
        for _ in range(8):
            ref, _ = calibrate()
            start = ref.ms() // 300000 * 300
            if start >= int(
                datetime(2026, 12, 19, 22, 30, tzinfo=timezone.utc).timestamp()
            ):
                break
            listing = kalshi_get(
                get, "/markets", dict(series_ticker="KXBTC15M", status="open", limit=5)
            )
            markets = [
                kalshi_market(m)
                for m in listing["markets"]
                if m["status"] == "active" and m["floor_strike"]
            ]
            active = [m for m in markets if m["start"] <= start < m["end"]]
            data = dict(
                markets=active,
                start=start,
                anchor=asdict(ref),
                errors=[],
                books=[],
                probes=[],
            )
            probe_at = ref.ms() + 30000
            while (
                len(active) == 1
                and ref.ms() < (start + 300) * 1000
                and len(data["errors"]) < 8
            ):
                if ref.ms() >= probe_at:
                    probe_at = ref.ms() + 30000
                    clock_probe(data)
                sent = ref.ms()
                try:
                    raw = kalshi_get(
                        get,
                        "/markets/" + active[0]["ticker"] + "/orderbook",
                        {"depth": 8},
                    )
                    received = ref.ms()
                    if received < (start + 300) * 1000:
                        data["books"].append([sent, received, kalshi_asks(raw)])
                except (
                    requests.RequestException,
                    ValueError,
                    TypeError,
                    KeyError,
                ) as exc:
                    data["errors"].append([ref.ms(), type(exc).__name__])
                time.sleep(max(0, 1 - (ref.ms() - sent) / 1000))
            check, _ = calibrate()
            data["end_minus_anchor_ms"] = check.ms() - ref.ms()
            (ROOT / f"kalshi_{start}.json").write_text(
                json.dumps(data, allow_nan=False)
            )
            print(start, len(data["books"]), len(data["errors"]), flush=True)
            time.sleep(max(0, start + 303 - ref.ms() / 1000))


def cover(a: float, b: float, one: str, two: str) -> str:
    """Nominal outcome buying Up with lower threshold and Down with higher one."""
    if a == b:
        return "equal"
    if one == two:
        return "one"
    return "both" if (a < b) == (one == "Up") else "neither"


def mid(values: list) -> float | None:
    return round(median(values), 6) if values else None


def kalshi_report() -> dict:
    raw = json.loads((ROOT / "kalshi_history.json").read_bytes())
    states = Counter()
    coverage = Counter()
    missing = []
    different = []
    deltas = []
    for t in week.schedule() + list(range(hist.START, hist.END, 900)):
        k = raw["markets"].get(str(t))
        if k is None:
            missing.append(t)
            continue
        path = (
            hist.ROOT / f"btc-up-or-down-15-min-{t}.json"
            if t >= week.END
            else week.ROOT / "markets" / f"{t}.json"
        )
        m = json.loads(path.read_bytes())
        if (
            k["start"] != t
            or m["start"] != t
            or m["minutes"] != 15
            or m["pm"] not in ("Up", "Down")
            or m["pm"] != m["lm"]
        ):
            raise ValueError("mismatched 15m archive")
        pm = float(m["pm_strike"])
        deltas.append(abs(pm - k["strike"]))
        states[m["pm"] + "_" + k["winner"]] += 1
        hedge = cover(pm, k["strike"], m["pm"], k["winner"])
        coverage[hedge] += 1
        if m["pm"] != k["winner"]:
            different.append(
                dict(start=t, pm_strike=pm, kalshi=k, pm=m["pm"], coverage=hedge)
            )
    active = set()
    rtts = []
    costs = {"up": [], "down": []}
    both = []
    blocks = []
    for path in sorted(ROOT.glob("kalshi_[0-9]*.json")):
        d = json.loads(path.read_bytes())
        convert, residual = clock_check(d)
        valid = residual is not None and abs(residual) <= 10 and len(d["markets"]) == 1
        blocks.append(
            dict(
                start=d["start"],
                rows=len(d["books"]),
                residual_ms=residual,
                errors=len(d["errors"]),
                included=valid,
            )
        )
        if not valid:
            continue
        active.add(d["markets"][0]["ticker"])
        for sent, received, levels in d["books"]:
            rtts.append(convert(received) - convert(sent))
            prices = [kalshi_cost(side) for side in levels]
            for side, p in zip(costs, prices):
                if p is not None:
                    costs[side].append(p)
            if None not in prices:
                both.append(sum(prices))
    return dict(
        series="KXBTC15M",
        open_kxbtc5m=raw["open5m"],
        contract_terms=raw["terms"],
        archive=dict(
            start=week.START,
            end=hist.END,
            paired=states.total(),
            missing=missing,
            pm_kalshi=states,
            ordered=coverage,
            median_abs_strike_usd=mid(deltas),
            disagreements=different,
        ),
        live=dict(
            blocks=blocks,
            markets=sorted(active),
            books=len(rtts),
            both_10=len(both),
            rtt_ms_median=mid(rtts),
            enough_10={k: len(v) for k, v in costs.items()},
            median_both_cost_usd=mid(both),
            min_both_cost_usd=round(min(both), 6) if both else None,
            median_10_cost_usd={k: mid(v) for k, v in costs.items()},
        ),
    )
