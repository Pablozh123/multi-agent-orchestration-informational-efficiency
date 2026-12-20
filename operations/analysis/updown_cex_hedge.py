"""Public BTC perpetual depth and offline stress tests for unhedged ten-share PM buys."""

from __future__ import annotations

import argparse
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from decimal import Decimal, ROUND_CEILING
from statistics import mean, median
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import time
from typing import Callable, NamedTuple

import requests

from operations.analysis.updown_confirmed import scan
from operations.analysis.updown_pairs import (
    below_minimum,
    delayed,
    eligible_blocks,
    read_block,
)
from operations.analysis.updown_reclock import timeline
from operations.collectors.updown_clock import calibrate, Anchor

ROOT = Path("data/live/btc10_cex")
PM = Path("data/live/btc10_20261219")
OUT = Path("data/results/updown_cex_hedge_20261219.json")
PUBLIC = {
    "binance": dict(
        terms="https://fapi.binance.com/fapi/v1/exchangeInfo",
        funding="https://fapi.binance.com/fapi/v1/fundingRate?symbol=BTCUSDT&limit=8",
        depth="https://fapi.binance.com/fapi/v1/depth?symbol=BTCUSDT&limit=5",
    ),
    "okx": dict(
        terms="https://www.okx.com/api/v5/public/instruments?instType=SWAP&instId=BTC-USDT-SWAP",
        funding="https://www.okx.com/api/v5/public/funding-rate-history?instId=BTC-USDT-SWAP&limit=8",
        depth="https://www.okx.com/api/v5/market/books?instId=BTC-USDT-SWAP&sz=5",
    ),
}


def public(get: Callable, venue: str, kind: str) -> dict:
    r = get(
        PUBLIC[venue][kind],
        allow_redirects=False,
        timeout=(3, 4),
        headers={"Cache-Control": "no-cache"},
    )
    if r.status_code != 200:
        raise ValueError("HTTP " + str(r.status_code))
    if len(r.content) > 5_000_000:
        raise ValueError("oversize payload")
    result = json.loads(r.content)
    if kind == "funding":
        if venue == "okx":
            if result["code"] != "0":
                raise ValueError("OKX funding unavailable")
            result = result["data"]
            key, code = "instId", "BTC-USDT-SWAP"
        else:
            key, code = "symbol", "BTCUSDT"
        if (
            not isinstance(result, list)
            or not 1 <= len(result) <= 8
            or any(e[key] != code for e in result)
        ):
            raise ValueError("invalid funding history")
        times = sorted(int(e["fundingTime"]) for e in result)
        if not 10**12 < times[0] <= times[-1] < 10**13:
            raise ValueError("invalid funding timestamps")
        return dict(events=times)
    if not isinstance(result, dict) or (
        venue == "okx" and (result["code"] != "0" or len(result["data"]) != 1)
    ):
        raise ValueError("invalid response")
    return result


def positive(x: object) -> float:
    n = float(x)
    if not 0 < n < 10**9 or isinstance(x, bool):
        raise ValueError("invalid price or quantity")
    return n


def terms(venue: str, d: dict) -> dict:
    if venue == "okx":
        m = d["data"][0]
        if (m["instId"], m["state"], m["ctType"], m["ctValCcy"], m["settleCcy"]) != (
            "BTC-USDT-SWAP",
            "live",
            "linear",
            "BTC",
            "USDT",
        ):
            raise ValueError("wrong OKX contract")
        if positive(m.get("ctMult", 1)) != 1:
            raise ValueError("unexpected multiplier")
        u = positive(m["ctVal"])
        return dict(
            unit=u,
            step=u * positive(m["lotSz"]),
            minimum=u * positive(m["minSz"]),
            notional=0.0,
            tick=positive(m["tickSz"]),
        )
    (m,) = [x for x in d["symbols"] if x["symbol"] == "BTCUSDT"]
    if (m["quoteAsset"], m["contractType"], m["status"]) != (
        "USDT",
        "PERPETUAL",
        "TRADING",
    ):
        raise ValueError("wrong Binance contract")
    f = {x["filterType"]: x for x in m["filters"]}
    return dict(
        unit=1.0,
        step=positive(f["LOT_SIZE"]["stepSize"]),
        minimum=positive(f["LOT_SIZE"]["minQty"]),
        notional=positive(f["MIN_NOTIONAL"]["notional"]),
        tick=positive(f["PRICE_FILTER"]["tickSize"]),
    )


def quote(venue: str, d: dict, m: dict) -> tuple:
    book = d["data"][0] if venue == "okx" else d
    ts = int(book["ts" if venue == "okx" else "T"])

    def levels(side: str) -> list:
        raw = book[side]
        if not 1 <= len(raw) <= 5:
            raise ValueError("incomplete depth")
        pairs = [[positive(x[0]), round(positive(x[1]) * m["unit"], 10)] for x in raw]
        if [x[0] for x in pairs] != sorted(
            {x[0] for x in pairs}, reverse=side == "bids"
        ):
            raise ValueError("unsorted levels")
        return pairs

    bids, asks = levels("bids"), levels("asks")
    if bids[0][0] >= asks[0][0] or not 10**12 < ts < 10**13:
        raise ValueError("invalid snapshot")
    return ts, bids, asks


def capture(venue: str, ref: Anchor, until: int) -> None:
    tape = ROOT / f"{venue}.jsonl"
    info = ROOT / f"{venue}.json"
    errors = Counter()
    count = failures = 0
    with requests.Session() as session:
        session.trust_env = False
        m = terms(venue, public(session.get, venue, "terms"))
        print(venue, m, flush=True)
        with tape.open("x", encoding="ascii") as output:
            while ref.ms() < until and count < 8400 and failures < 10:
                start = ref.ms()
                try:
                    t, b, a = quote(venue, public(session.get, venue, "depth"), m)
                    stop = ref.ms()
                    if not -500 <= stop - t <= 3000 or stop - start > 2000:
                        raise ValueError("stale receipt")
                    output.write(
                        json.dumps(
                            [start, stop, t, b, a],
                            separators=(",", ":"),
                            allow_nan=False,
                        )
                        + "\n"
                    )
                    count += 1
                    failures = 0
                    if count % 300 == 0:
                        output.flush()
                        print(venue, count, stop, dict(errors), flush=True)
                except (
                    requests.RequestException,
                    ValueError,
                    KeyError,
                    TypeError,
                    IndexError,
                ) as exc:
                    errors[
                        str(exc)[:40]
                        if isinstance(exc, ValueError)
                        else type(exc).__name__
                    ] += 1
                    failures += 1
                    time.sleep(min(15, 2**failures))
                time.sleep(max(0, (500 + start - ref.ms()) / 1000))
        summary = dict(
            venue=venue,
            anchor=asdict(ref),
            until=until,
            terms=m,
            count=count,
            errors=errors,
            sha256=sha256(tape.read_bytes()).hexdigest(),
        )
        info.write_text(json.dumps(summary, indent=2, allow_nan=False))


class Frame(NamedTuple):
    asked: int
    received: int
    stamp: int
    bids: list
    asks: list

    def fresh(self) -> bool:
        return (
            0 <= self.received - self.stamp <= 500
            and 0 <= self.received - self.asked <= 500
        )

    def mid(self) -> float:
        return (self.bids[0][0] + self.asks[0][0]) / 2

    def top(self) -> dict:
        return dict(
            request_ms=self.asked,
            receipt_ms=self.received,
            exchange_ms=self.stamp,
            bid=self.bids[0],
            ask=self.asks[0],
        )


def at(tape: list[Frame], when: int) -> Frame | None:
    i = bisect_right(tape, when, key=lambda row: row.received)
    if i:
        b = tape[i - 1]
        if b.fresh() and when - b.stamp <= 1000:
            return b
    return None


def next_book(tape: list[Frame], when: int) -> Frame | None:
    """First independent request only, no later retries to find a better fill."""
    i = bisect_left(tape, when, key=lambda row: row.asked)
    if i < len(tape):
        b = tape[i]
        if b.fresh() and b.stamp >= when and b.received - when <= 1000:
            return b
    return None


def size(m: dict, price: float, target: int) -> float:
    step = Decimal(str(m["step"]))
    nominal = Decimal(str(max(m["notional"], target)))
    want = max(Decimal(str(m["minimum"])), nominal / Decimal(str(price)))
    return float((want / step).to_integral_value(rounding=ROUND_CEILING) * step)


def walk(levels: list, qty: float) -> float | None:
    need = qty
    paid = 0.0
    for p, q in levels:
        hit = min(need, q)
        paid += p * hit
        need -= hit
        if need <= 1e-12:
            return paid / qty
    return None


def hedge(case: dict, tape: list[Frame], m: dict, delay: int, target: int) -> dict:
    t, end = case["t"], case["end_ms"]
    view = at(tape, t)
    if not view:
        return dict(status="no_view")
    long = case["side"] == "down"
    sign = 1 if long else -1
    qty = size(m, view.mid(), target)
    entry = next_book(tape, t + delay)
    lot = dict(btc=qty, view_ms=view.received - t)
    if not entry:
        return dict(lot, status="entry_unknown")
    if entry.received >= end:
        return dict(lot, status="too_late")
    p = walk(entry.asks if long else entry.bids, qty)
    if p is None:
        return dict(lot, status="entry_depth")
    if p * qty < m["notional"]:
        return dict(lot, status="below_notional")
    lot.update(
        entry_book=entry.top(),
        entry_ms=entry.received - t,
        entry_price=p,
        notional_usdt=round(p * qty, 8),
    )
    close = next_book(tape, end + 100)
    if not close:
        return dict(lot, status="exit_unknown")
    x = walk(close.bids if long else close.asks, qty)
    if x is None:
        return dict(lot, status="exit_depth")
    if x * qty < m["notional"]:
        return dict(lot, status="exit_below_notional")
    gross = sign * (x - p) * qty
    rate = 0.0005
    fee = rate * qty * (p + x)
    pm = (10 if case["winner"].lower() == case["side"] else 0) - case["pm_cost"]
    move = (case["pm_cost"] / (qty * p) + 2 * rate) / (1 - sign * rate)
    return dict(
        lot,
        status="both",
        exit_book=close.top(),
        exit_ms=close.received - end,
        exit_price=x,
        gross_usdt=round(gross, 8),
        fee_usdt=round(fee, 8),
        net_usdt=round(gross - fee, 8),
        bare_pm_usd=round(pm, 8),
        combined_at_par=round(pm + gross - fee, 8),
        break_even_bp=round(10000 * move, 4),
    )


def basis(tape: list[Frame], start: int, end: int, strike: float, final: float) -> dict:
    """One-second left endpoints of last 60 seconds, using only prior receipts."""
    first, last = at(tape, start), at(tape, end)
    prices = [b.mid() for t in range(end - 60000, end, 1000) if (b := at(tape, t))]
    result = dict(observations=len(prices), direction=None, twap_side=None)
    if first and last:
        result.update(
            open_mid=first.mid(),
            close_mid=last.mid(),
            direction="Up" if last.mid() >= first.mid() else "Down",
        )
    if len(prices) == 60:
        twap = mean(prices)
        result.update(
            twap=round(twap, 6),
            twap_side="Up" if twap >= strike else "Down",
            twap_minus_pm_final=round(twap - final, 6),
        )
    return result


def read_books(root: Path, meta: dict, probes: list[dict]) -> list[Frame]:
    raw = (root / f"{meta['venue']}.jsonl").read_bytes()
    if sha256(raw).hexdigest() != meta["sha256"]:
        raise ValueError("book digest mismatch")
    convert = timeline(meta["anchor"], probes)
    tape = []
    for line in raw.splitlines():
        t, r, s, b, a = json.loads(line)
        row = Frame(convert(t), convert(r), s, b, a)
        if row.asked > row.received or (tape and row.asked < tape[-1].received):
            raise ValueError("inconsistent receipt timeline")
        tape.append(row)
    if not tape or len(tape) != meta["count"] or len(tape) > 8400:
        raise ValueError("invalid size")
    return tape


def totals(records: list[dict]) -> dict:
    both = [r for r in records if r["status"] == "both"]
    losses = [r for r in both if r["bare_pm_usd"] < 0]
    out = dict(
        resolved_pairs=len(both),
        statuses=Counter(r["status"] for r in records),
        pm_losses=len(losses),
        perp_on_losses_usdt=round(sum(r["net_usdt"] for r in losses), 8)
        if losses
        else None,
        lessened=sum(r["net_usdt"] > 0 for r in losses),
        rescued=sum(r["combined_at_par"] >= 0 for r in losses),
    )
    for key in ("gross_usdt", "fee_usdt", "net_usdt", "bare_pm_usd", "combined_at_par"):
        out[key] = round(sum(r[key] for r in both), 8) if both else None
    return out


def settled(root: Path, market: dict) -> dict | None:
    slug = market["slug"].replace("updown", "up-or-down").replace("m-", "-min-")
    p = root / f"{slug}.audit.json"
    if not p.exists():
        return None
    raw = p.read_bytes()
    r = json.loads(raw)
    final, strike = positive(r["pm_final"]), positive(r["pm_strike"])
    if (
        r["market_status"] != "RESOLVED"
        or r["pm_closed"] is not True
        or r["slug"] != slug
        or r["exact_tokens_and_source"] is not True
        or r["pm"] != ("Up" if final >= strike else "Down")
        or market["strike"] not in (None, strike)
    ):
        raise ValueError("settlement mismatch")
    return dict(
        strike=strike, final=final, winner=r["pm"], audit_sha256=sha256(raw).hexdigest()
    )


def control_case(tape: dict, m: dict, *, step_ms: int = 50) -> dict:
    """Separate PM-only control, without conditioning on any Limitless data."""
    begin = m["start"] * 1000 + 60000
    for t in range(begin, begin + 2000, step_ms):
        books = tape.get(t, {})
        up, down = books.get(m["up"]), books.get(m["down"])
        if any(not v or v[0] is None or not v[6] for v in (up, down)):
            continue
        side = "up" if up[0] <= down[0] else "down"
        token = m[side]
        limit = books[token][1]
        case = dict(t=t, market=m["slug"], side=side, pm_limit=limit)
        _, arrival = delayed(tape, t, token, 200)
        if not arrival or below_minimum(arrival, limit, 10):
            return dict(case, status="unknown_pm")
        if arrival[0] is None or arrival[1] > limit:
            return dict(case, status="miss")
        return dict(case, status="observed", pm_cost=arrival[0])
    return dict(market=m["slug"], status="no_pair")


def signals(root: Path, start: int, until: int) -> dict:
    """Use only existing verified PM and Limitless captures. Never select using the winner."""
    valid = eligible_blocks(root)
    if not valid:
        raise ValueError("Missing timed BTC capture")
    found, seen, sources, contracts = [], set(), {}, {}
    controls = []
    for block in sorted(valid):
        if not start < (block // 300 + 1) * 300000 < until:
            continue
        tape, markets = {10: defaultdict(dict)}, {}
        for folder, venue in (("updown", "pm"), ("updown_limitless/rest", "limitless")):
            path = root / folder / str(block) / "btc.json"
            read_block(
                path, venue, markets, tape, sources, 0, isolate=venue == "limitless"
            )
            if "strike_proofs" in sources[path.as_posix()]:
                raise ValueError("External strike evidence is not part of this capture")
        found.extend(scan(tape[10], markets, 10, seen))
        for token, m in markets.items():
            if (
                token == m["up"]
                and m["venue"] == "pm"
                and start < m["end"] * 1000 < until
            ):
                contracts[m["slug"]] = m
                if m["start"] >= 1797717900 and m["start"] == block // 300 * 300:
                    controls.append(control_case(tape[10], m))
    matched = {}
    for slug, m in contracts.items():
        outcome = settled(root / "updown_limitless", m)
        if outcome:
            matched[slug] = dict(
                outcome, start_ms=m["start"] * 1000, end_ms=m["end"] * 1000
            )
    cases = [r for r in found if r["market"] in matched and start <= r["t"] < until]
    return dict(
        markets=matched,
        unsettled=sorted(set(contracts) - matched.keys()),
        matched_cases=cases,
        controls=[r for r in controls if r["market"] in matched],
        all_signals_in_blocks=len(found),
        pm_statuses=Counter(r["status"] for r in cases),
        source_hashes={
            Path(k).relative_to(root).as_posix(): v["sha256"]
            for k, v in sources.items()
        },
    )


def compare(tape: list[Frame], terms: dict, markets: dict, cases: list[dict]) -> dict:
    diagnostics = {
        k: basis(tape, m["start_ms"], m["end_ms"], m["strike"], m["final"])
        for k, m in markets.items()
    }
    directions = [k for k, v in diagnostics.items() if v["direction"]]
    twaps = [k for k, v in diagnostics.items() if v["twap_side"]]
    offsets = [abs(diagnostics[k]["twap_minus_pm_final"]) for k in twaps]
    basis_stats = dict(
        directions=len(directions),
        disagreements=sum(
            diagnostics[k]["direction"] != markets[k]["winner"] for k in directions
        ),
        twaps=len(twaps),
        twap_disagreements=sum(
            diagnostics[k]["twap_side"] != markets[k]["winner"] for k in twaps
        ),
        median_absolute_basis=median(offsets) if offsets else None,
        markets=diagnostics,
    )
    return dict(basis=basis_stats, **scenarios(tape, terms, markets, cases))


def scenarios(tape: list[Frame], terms: dict, markets: dict, cases: list[dict]) -> dict:
    runs = {}
    summary = {}
    observed = [case for case in cases if "pm_cost" in case]
    for delay in (2000, 600):
        for target in (10, 1000):
            label = f"{delay}ms_{target}"
            rows = []
            for row in observed:
                slug = row["market"]
                merged = dict(row, **markets[slug])
                trade = hedge(merged, tape, terms, delay, target)
                runs.setdefault(slug, {})[label] = trade
                rows.append(trade)
            summary[label] = totals(rows)
    return dict(scenarios=runs, summary=summary)


def analyse() -> dict:
    data = {v: json.loads((ROOT / f"{v}.json").read_bytes()) for v in PUBLIC}
    m = data["binance"]
    anchor = m["anchor"]
    first = anchor["utc_ms"]
    duration = m["until"] - first
    probes = [
        json.loads(p.read_bytes())
        for p in sorted((PM / "data/live/updown_timing/live").glob("*.json"))
        if anchor["origin_ns"] <= int(p.stem) < anchor["origin_ns"] + duration * 1e6
    ]
    if not probes:
        raise ValueError("missing external time checks")
    correction = timeline(anchor, probes)
    end = correction(m["until"])
    pm = signals(PM / "extended/data/live", int(first), end)
    info = {}
    for venue, meta in data.items():
        if (
            meta["venue"] != venue
            or meta["anchor"] != anchor
            or meta["until"] != m["until"]
        ):
            raise ValueError("incompatible clocks")
        tape = read_books(ROOT, meta, probes)
        fees = json.loads((ROOT / f"{venue}.funding.json").read_bytes())
        if (
            fees["at_ms"] < end
            or min(fees["events"]) >= first
            or any(first <= t <= end for t in fees["events"])
        ):
            raise ValueError("cannot assume no funding payment")
        fresh = [b for b in tape if b.fresh()]
        if not fresh:
            raise ValueError("no fresh books")
        q = meta["terms"]
        info[venue] = dict(
            meta,
            public=PUBLIC[venue],
            pm_only_control=scenarios(tape, q, pm["markets"], pm["controls"]),
            funding=fees,
            fresh=len(fresh),
            first_fresh_book=fresh[0].top(),
            first_ms=tape[0].received,
            last_ms=tape[-1].received,
            median_rtt_ms=median([b.received - b.asked for b in fresh]),
            median_source_age_ms=median([b.received - b.stamp for b in fresh]),
            median_spread=round(
                median([b.asks[0][0] - b.bids[0][0] for b in fresh]), 6
            ),
            median_target10_btc=median([size(q, b.mid(), 10) for b in fresh]),
            median_target10_usdt=round(
                median([size(q, b.mid(), 10) * b.mid() for b in fresh]), 6
            ),
            **compare(tape, q, pm["markets"], pm["matched_cases"]),
        )
    return dict(
        method="docs/project/BTC10_CEX_2026-12-19.md",
        pm=pm,
        venues=info,
        clock_probes=len(probes),
        probes_sha256=sha256(json.dumps(probes, sort_keys=True).encode()).hexdigest(),
        correction_at_end_ms=end - m["until"],
        fee_per_side_bp=5,
        scenario="Forced full Limitless failure. BTC linear perpetual. PM USD and USDT at par only in combined_at_par.",
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--record", type=int, choices=range(1, 67), metavar="MINUTES")
    mode.add_argument("--funding", action="store_true")
    args = parser.parse_args()
    if args.funding:
        ref, _ = calibrate()
        with requests.Session() as s:
            s.trust_env = False
            for venue in PUBLIC:
                fees = public(s.get, venue, "funding")
                (ROOT / f"{venue}.funding.json").write_text(
                    json.dumps(dict(fees, at_ms=ref.ms()))
                )
        return
    if not args.record:
        data = analyse()
        OUT.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
        print({v: r["summary"]["2000ms_10"] for v, r in data["venues"].items()})
        return
    ROOT.mkdir(parents=True, exist_ok=True)
    ref, _ = calibrate()
    until = ref.ms() + args.record * 60000
    with ThreadPoolExecutor(2) as pool:
        jobs = [pool.submit(capture, venue, ref, until) for venue in PUBLIC]
        for job in jobs:
            job.result()


if __name__ == "__main__":
    main()
