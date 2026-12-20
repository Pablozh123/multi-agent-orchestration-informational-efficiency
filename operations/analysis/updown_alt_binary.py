"""Replay Outfox vs Polymarket and Limitless, with an independent Kalshi check."""

import json
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
from math import ceil
from pathlib import Path

from operations.analysis.updown_alt_kalshi import (
    cover,
    kalshi_capture,
    kalshi_report,
    mid,
)
from operations.analysis.updown_confirmed import limit_cost, scan
from operations.analysis.updown_pairs import (
    STEP,
    ask,
    below_minimum,
    delayed,
    depth,
    eligible_blocks,
    read_block,
)
from operations.analysis.updown_reclock import digest
from operations.collectors.updown_outfox import (
    FEED,
    ROOT,
    STOP,
    Book,
    mirror_report,
    read_fox,
    record,
    save_terms,
    settle_book,
)

MAIN = Path("data/live/btc10_20261219/extended/data/live")
OUTPUT = Path("data/results/updown_alt_binary_20261219.json")
FEE = 0.0014
MINIMUM = 10
ADAPTIVE_START = int(datetime(2026, 12, 19, 22, 45, tzinfo=timezone.utc).timestamp())
FORWARD_MS = int(datetime(2026, 12, 19, 23, tzinfo=timezone.utc).timestamp() * 1000)
FOX = dict(venue="fox", minimum=None, minimum_notional=0, rate=0)


def before(books: list[Book], t: int) -> Book | None:
    i = bisect_right(books, t, key=lambda b: b.received)
    return books[i - 1] if i and books[i - 1].fresh(t) else None


def after(books: list[Book], due: int, epoch: int) -> Book | None:
    for i in range(bisect_left(books, due, key=lambda b: b.sent), len(books)):
        b = books[i]
        if b.epoch != epoch or b.received > due + 2000:
            break
        if b.stamp >= due:
            return b if b.fresh(b.received) else None
    return None


def direction(m: dict, fox: dict) -> str | None:
    if (
        m["source"] != FEED
        or m["start"] != fox["start"]
        or m["end"] != fox["end"]
        or m["strike"] is None
    ):
        return None
    first = Decimal(m.get("strike_text", str(m["strike"])))
    second = Decimal(fox["threshold"])
    if first == second:
        return None
    return "up" if first < second else "down"


def reprice(m: dict, q: tuple | None, n: int) -> tuple | None:
    if q is None:
        return None
    return (*(ask(m, q[5], n) or (None, None)), *q[2:])


def recheck(tape: dict, m: dict, books: list[Book], row: dict, lag: int) -> dict:
    t, n, side, hl = row["t"], row["shares"], row["side"], row["hedge_limit"]
    cap = limit_cost(m, row["limit"], n)
    delay = 200 if m["venue"] == "pm" else m["delay_ms"] + 50
    at, first = delayed(tape, t, m[side], delay)
    if row["adaptive"]:
        first = reprice(m, first, n)
    if not first or below_minimum(first, row["limit"], n):
        return dict(status="unknown_first", stress=-cap)
    if first[0] is None or first[1] > row["limit"]:
        if m["venue"] != "pm" and depth(first[5], row["limit"]):
            return dict(status="possible_partial_first", stress=-cap)
        return dict(status="miss", stress=0)
    b = after(books, at + 250 + lag, row["epoch"])
    if b is None:
        return dict(status="unknown_hedge", stress=-first[0])
    levels = b.opposite(side)
    shown = min(n, depth(levels, hl))
    out = dict(
        status="first_only",
        stress=-first[0],
        shown=shown,
        receipt_ms=b.received - t,
        book_ms=b.stamp - t,
    )
    hedge = ask(FOX, levels, n)
    if hedge and hedge[1] <= hl:
        if n > 10 and hedge[0] < MINIMUM:
            return dict(out, status="below_minimum")
        # Diagnostic only. A later quote cannot remove a gap from the earlier path.
        first_ticks = (tape.get(i, {}).get(m[side]) for i in range(t, at + 1, STEP))
        hedge_ticks = (before(books, i) for i in range(t, b.received, STEP))
        sampled = all(
            q and q[2] == first[2] and depth(q[5], row["limit"]) >= n
            for q in first_ticks
        )
        sampled = sampled and all(
            q and q.epoch == b.epoch and depth(q.opposite(side), hl) >= n
            for q in hedge_ticks
        )
        out.update(
            status="both",
            stress=round(n * (1 - FEE) - first[0] - hedge[0], 6),
            first_ms=at - t,
            sampled_throughout=sampled,
        )
    return out


def direct(
    tape: dict,
    m: dict,
    fox: dict,
    books: list[Book],
    size: int | None,
    *,
    confirm: bool = True,
) -> dict | None:
    """First signal per block. The unconfirmed variant is diagnostic only."""
    side = direction(m, fox)
    if not side:
        return None
    for b in books:
        t = ceil(b.received / STEP) * STEP
        ref = (b.sent - 1000) // STEP * STEP if confirm else t
        if ref < m.get("strike_at", 0) or t + 2000 >= m["end"] * 1000 or not b.fresh(t):
            continue
        x, y = tape.get(ref, {}).get(m[side]), tape.get(t, {}).get(m[side])
        n = size
        if n is None:
            levels = b.opposite(side)
            if not levels or levels[0][0] < 0.1:
                continue
            n = 10 * ceil(Decimal(MINIMUM) / (10 * Decimal(str(levels[0][0]))))
            x, y = reprice(m, x, n), reprice(m, y, n)
        if (
            not x
            or not y
            or x[2] != y[2]
            or x[0] is None
            or y[0] is None
            or y[1] > x[1]
        ):
            continue
        old = before(books, ref) if confirm else b
        if not old or old.epoch != b.epoch or (confirm and old.stamp >= b.stamp):
            continue
        old_order = ask(FOX, old.opposite(side), n)
        new_order = ask(FOX, b.opposite(side), n)
        if not old_order or not new_order or new_order[1] > old_order[1]:
            continue
        minimum = min(new_order[0], old_order[0]) >= MINIMUM
        if n > 10 and not minimum:
            continue
        payout = n * (1 - FEE)
        if limit_cost(m, x[1], n) + old_order[1] * n >= payout - 0.0001:
            continue
        net = round(payout - limit_cost(m, y[1], n) - new_order[1] * n, 6)
        if net <= 0.0001:
            continue
        row = dict(
            t=t,
            ref=ref if confirm else None,
            epoch=b.epoch,
            side=side,
            market=m["slug"],
            venue=m["venue"],
            strike=m.get("strike_text", str(m["strike"])),
            fox_threshold=fox["threshold"],
            outcome=fox["outcome"],
            minutes=(m["end"] - m["start"]) // 60,
            shares=n,
            adaptive=size is None,
            remaining_s=(m["end"] * 1000 - t) / 1000,
            minimum=minimum,
            limit=y[1],
            hedge_limit=new_order[1],
            limit_net=net,
            visible_net=round(payout - y[0] - new_order[0], 6),
            age_ms=t - b.stamp,
            rest_ms=b.received - b.sent,
        )
        row["delays"] = {
            str(lag): recheck(tape, m, books, row, lag) for lag in (300, 600, 1000)
        }
        return row
    return None


def support(books: list[Book], n: int) -> Counter:
    """Fresh direction snapshots at entry and independent book 300 ms later."""
    counts = Counter()
    for b in books:
        if not b.fresh(b.received):
            continue
        check = after(books, b.received + 300, b.epoch)
        for side in ("up", "down"):
            counts["sides"] += 1
            initial = ask(FOX, b.opposite(side), n)
            if initial is None:
                continue
            counts["full"] += 1
            counts["minimum"] += initial[0] >= MINIMUM
            if check is None:
                counts["no_followup"] += 1
                continue
            later = ask(FOX, check.opposite(side), n)
            if later and later[1] <= initial[1]:
                counts["both_visible_again"] += 1
                counts["both_above_floor"] += min(later[0], initial[0]) >= MINIMUM
    return counts


def trade_report(rows: list[dict]) -> dict:
    def total(values: list) -> float | None:
        return round(sum(values), 6) if values else None

    delays = {}
    for lag in ("300", "600", "1000"):
        obs = [r["delays"][lag] for r in rows]
        richer = [
            d["stress"] - r["shares"] * (0.014 - FEE) * (d["status"] == "both")
            for r, d in zip(rows, obs)
        ]
        delays[lag] = dict(
            status=Counter(d["status"] for d in obs),
            sampled_throughout=sum(d.get("sampled_throughout", False) for d in obs),
            stress_usd=total([d["stress"] for d in obs]),
            stress_high_fee_usd=total(richer),
            median_ms=mid([d["receipt_ms"] for d in obs if "receipt_ms" in d]),
        )
    return dict(
        signals=len(rows),
        above_floor=sum(r["minimum"] for r in rows),
        side=Counter(r["side"] for r in rows),
        minutes=Counter(str(r["minutes"]) for r in rows),
        limit_net_usd=total([r["limit_net"] for r in rows]),
        visible_net_usd=total([r["visible_net"] for r in rows]),
        high_fee_positive=sum(
            r["limit_net"] - r["shares"] * (0.014 - FEE) > 0.0001 for r in rows
        ),
        median_remaining_s=mid([r["remaining_s"] for r in rows]),
        delays=delays,
    )


def forward(rows: list[dict]) -> dict:
    cohort = [
        r
        for r in rows
        if r["venue"] == "limitless"
        and r["minutes"] == 15
        and r["shares"] == 50
        and r["t"] >= FORWARD_MS
    ]
    result = trade_report(cohort)
    for lag, values in result["delays"].items():
        guarded = [min(r["limit_net"], r["delays"][lag]["stress"]) for r in cohort]
        values["at_limits_usd"] = round(sum(guarded), 6) if guarded else None
    return result


def replacement(signal: dict, m: dict, fox: dict | None, books: list[Book]) -> dict:
    side, t = signal["side"], signal["t"]
    b = before(books, t)
    out = dict(
        venue="pm",
        market=m["slug"],
        shares=10,
        t=t,
        minutes=(m["end"] - m["start"]) // 60,
        original=signal["status"],
        fresh=bool(b),
        enough_10=False,
        ordered=False,
        nominal=False,
        minimum=False,
    )
    if not b or not fox:
        return out
    out["ordered"] = direction(m, fox) == side
    qty = ask(FOX, b.opposite(side), 10)
    if not qty:
        return out
    net = round(10 * (1 - FEE) - limit_cost(m, signal["pm_limit"], 10) - qty[1] * 10, 6)
    return dict(
        out,
        enough_10=True,
        minimum=qty[0] >= MINIMUM,
        limit_net=net,
        nominal=out["ordered"] and net > 0.0001,
    )


def first(rows: list[dict]) -> list[dict]:
    unique = {}
    for r in sorted(rows, key=lambda x: x["t"]):
        variant = "adaptive" if r.get("adaptive") else r["shares"]
        unique.setdefault((r["venue"], r["market"], variant), r)
    return list(unique.values())


def joint_books(tape: dict, m: dict, fox: dict, books: list[Book], n: int) -> Counter:
    counts = Counter()
    preferred = direction(m, fox)
    if not preferred:
        return counts
    for b in books:
        t = ceil(b.received / STEP) * STEP
        if not b.fresh(t) or t < m.get("strike_at", 0) or t + 2000 >= m["end"] * 1000:
            continue
        for side in ("up", "down"):
            quote = tape.get(t, {}).get(m[side])
            if not quote or quote[0] is None:
                continue
            hedge = ask(FOX, b.opposite(side), n)
            if not hedge:
                continue
            counts[side + "_depth"] += 1
            net = n * (1 - FEE) - limit_cost(m, quote[1], n) - n * hedge[1]
            if net > 0.0001:
                counts[side + "_positive"] += 1
                if preferred == side:
                    counts[side + "_ordered_positive"] += 1
                    if hedge[0] >= MINIMUM:
                        counts[side + "_above_floor"] += 1
    return counts


def paired_block(start: int) -> dict:
    """Cache validated block summaries. Preserve the first signal across block boundaries."""
    slot = start // 300 * 300
    local = ROOT / f"rest_{slot}.json"
    paths = {
        v: MAIN / base / str(start) / "btc.json"
        for v, base in (("pm", "updown"), ("limitless", "updown_limitless/rest"))
    }
    files = [local, *paths.values()]
    fingerprints = {p.as_posix(): digest(p) if p.exists() else None for p in files}
    tapes = [p.with_suffix(f".{v}.gz") for v, p in paths.items()]
    if local.exists():
        tapes.append(local.with_suffix(".gz"))
    stamps = [(p.stat().st_size, p.stat().st_mtime_ns) for p in tapes]
    code = [
        digest(Path(f.__code__.co_filename))
        for f in (paired_block, read_block, scan, read_fox)
    ]
    key = sha256(json.dumps([code, fingerprints, stamps]).encode()).hexdigest()
    cache = ROOT / "derived" / f"{start}.json"
    if cache.exists():
        data = json.loads(cache.read_bytes())
        if data["key"] == key:
            return data
    markets = {}
    sources = {}
    tape = {n: defaultdict(dict) for n in (10, 50)}
    for venue, path in paths.items():
        read_block(path, venue, markets, tape, sources, 0, isolate=venue == "limitless")
    foxes, books, residual = read_fox(local) if local.exists() else ([], {}, None)
    by_end = {(m["start"], m["end"]): m for m in foxes}
    frozen = {r["market"]: r for r in scan(tape[10], markets, 10, set())}
    direct_rows = []
    adaptive = []
    exploratory = []
    crossing = {}
    original = []
    for token, m in markets.items():
        if token != m["up"]:
            continue
        fox = by_end.get((m["start"], m["end"]))
        seq = books.get(fox["outcome"], []) if fox else []
        if m["slug"] in frozen:
            original.append(replacement(frozen[m["slug"]], m, fox, seq))
        if not seq:
            continue
        if m["start"] >= ADAPTIVE_START:
            funded = direct(tape[10], m, fox, seq, None)
            if funded:
                adaptive.append(funded)
        minutes = (m["end"] - m["start"]) // 60
        for n, frames in tape.items():
            label = f"{m['venue']}_{minutes}m_{n}"
            counts = joint_books(frames, m, fox, seq, n)
            crossing[label] = dict(
                market=m["slug"], counts=counts, side=direction(m, fox)
            )
            opportunity = direct(frames, m, fox, seq, n)
            if opportunity:
                direct_rows.append(opportunity)
            initial = direct(frames, m, fox, seq, n, confirm=False)
            if initial:
                exploratory.append(initial)
    data = dict(
        start=start,
        key=key,
        inputs=fingerprints,
        residual=residual,
        sources=sources,
        signals=original,
        direct=direct_rows,
        adaptive=adaptive,
        exploratory=exploratory,
        crossing=crossing,
    )
    cache.parent.mkdir(exist_ok=True)
    cache.with_suffix(".tmp").write_text(json.dumps(data, allow_nan=False))
    cache.with_suffix(".tmp").replace(cache)
    return data


def audit_fox(markets: list[dict]) -> dict:
    states = Counter()
    coverage = Counter()
    deltas = []
    anomalies = []
    for m in markets:
        minutes = (m["end"] - m["start"]) // 60
        audit = (
            MAIN
            / "updown_limitless"
            / f"btc-up-or-down-{minutes}-min-{m['start']}.audit.json"
        )
        path = ROOT / "settled" / f"{m['outcome']}.json"
        if not path.exists() or not audit.exists():
            states["pending"] += 1
            continue
        d = json.loads(audit.read_bytes())
        s = json.loads(path.read_bytes())
        if (
            s["outcome"] != m["outcome"]
            or s["description"] != m["description"]
            or d["slug"] + ".audit.json" != audit.name
        ):
            raise ValueError("wrong settlement")
        if (
            not d["exact_tokens_and_source"]
            or not d["pm_closed"]
            or d["market_status"] != "RESOLVED"
            or d["pm"] not in ("Up", "Down")
            or d["pm"] != d["lm"]
            or d["pm_final"] is None
            or s["winner"] is None
        ):
            states["unverified"] += 1
            continue
        pm = float(d["pm_strike"])
        strike = float(m["threshold"])
        deltas.append(abs(pm - strike))
        states[d["pm"] + "_" + s["winner"]] += 1
        hedge = cover(pm, strike, d["pm"], s["winner"])
        coverage[hedge] += 1
        proxy = "Up" if float(d["pm_final"]) > strike else "Down"
        if proxy != s["winner"] or d["pm"] != s["winner"]:
            anomalies.append(
                dict(
                    outcome=m["outcome"],
                    pm=d["pm"],
                    fox=s["winner"],
                    pm_final_rule=proxy,
                    pm_final=d["pm_final"],
                    threshold=strike,
                    ordered=hedge,
                )
            )
    return dict(
        pm_fox=states,
        verified=len(deltas),
        ordered=coverage,
        median_abs_strike_usd=mid(deltas),
        max_abs_strike_usd=round(max(deltas), 8) if deltas else None,
        exceptions=anomalies,
    )


def venue_report() -> dict:
    clocks = []
    by_id = {}
    stats = {}
    for minutes in (5, 15):
        rtts = []
        ages = []
        spread = []
        support_n = {str(n): Counter() for n in (10, 50)}
        markets = {}
        for p in sorted(ROOT.glob("rest_*.json")):
            entries, books, residual = read_fox(p)
            if minutes == 5:
                clocks.append(residual)
            for m in entries:
                if m["end"] - m["start"] != minutes * 60:
                    continue
                oid = m["outcome"]
                if (
                    by_id.setdefault(oid, m) != m
                    or markets.setdefault(m["start"], m) != m
                ):
                    raise ValueError("inconsistent outcome")
                seq = books.get(oid, [])
                rtts.extend(b.received - b.sent for b in seq)
                ages.extend(b.received - b.stamp for b in seq)
                spread.extend(
                    b.up[0][0] + b.down[0][0] - 1
                    for b in seq
                    if b.up and b.down and b.fresh(b.received)
                )
                for n, counts in support_n.items():
                    counts.update(support(seq, int(n)))
        stats[str(minutes) + "m"] = dict(
            markets=len(markets),
            books=len(rtts),
            median_rtt_ms=mid(rtts),
            median_spread=mid(spread),
            median_age_ms=mid(ages),
            age_0_500ms=sum(0 <= a <= 500 for a in ages),
            age_0_1000ms=sum(0 <= a <= 1000 for a in ages),
            support=support_n,
            settlements=audit_fox(list(markets.values())),
        )
    terms = [json.loads(p.read_bytes()) for p in sorted(ROOT.glob("terms_*.json"))]
    return dict(
        terms=terms, clock_residuals_ms=clocks, markets=stats, mirror=mirror_report()
    )


def pair_report() -> dict:
    blocks = [paired_block(t) for t in sorted(eligible_blocks(MAIN) or [])]
    if not blocks:
        raise ValueError("no aligned blocks")
    start = min(json.loads(p.read_bytes())["start"] for p in ROOT.glob("rest_*.json"))
    original = first([r for b in blocks for r in b["signals"]])
    original = [r for r in original if start * 1000 <= r["t"] < STOP * 1000]
    replacements = {
        k: sum(r[k] for r in original)
        for k in ("fresh", "ordered", "enough_10", "nominal", "minimum")
    }
    replacements.update(
        signals=len(original), original_status=Counter(r["original"] for r in original)
    )
    opportunities = first([r for b in blocks for r in b["direct"]])
    single = first([r for b in blocks for r in b["exploratory"]])
    adaptive = first([r for b in blocks for r in b["adaptive"]])
    crossing = {}
    for label in sorted(set().union(*(b["crossing"] for b in blocks))):
        rows = [b["crossing"][label] for b in blocks if label in b["crossing"]]
        totals = Counter()
        for r in rows:
            totals.update(r["counts"])
        crossing[label] = dict(markets=len({r["market"] for r in rows}), counts=totals)
    combined = {}
    diagnostic = {}
    for venue in ("pm", "limitless"):
        for n in (10, 50):
            diagnostic[f"{venue}_{n}"] = trade_report(
                [r for r in single if r["venue"] == venue and r["shares"] == n]
            )
            rows = [
                r for r in opportunities if r["venue"] == venue and r["shares"] == n
            ]
            window = {
                "first_hour": [r for r in rows if r["t"] < (start + 3600) * 1000],
                "last_hour": [r for r in rows if r["t"] >= (STOP - 3600) * 1000],
            }
            combined[f"{venue}_{n}"] = dict(
                trade_report(rows),
                periods={
                    k: dict(signals=len(v), base=trade_report(v)["delays"]["300"])
                    for k, v in window.items()
                },
            )
    return dict(
        start=start,
        planned_stop=STOP,
        aligned_slots=[b["start"] for b in blocks if b["crossing"]],
        inputs_sha256=sha256(
            json.dumps([b["inputs"] for b in blocks], sort_keys=True).encode()
        ).hexdigest(),
        frozen_pm_lm=replacements,
        simultaneous=crossing,
        signals=combined,
        adaptive_from=ADAPTIVE_START,
        adaptive_signals={
            v: trade_report([r for r in adaptive if r["venue"] == v])
            for v in ("pm", "limitless")
        },
        adaptive_events=adaptive,
        exploratory_first_quote=diagnostic,
        first_quote_lm_50=[
            r for r in single if r["shares"] == 50 and r["venue"] == "limitless"
        ],
        forward_lm_15m_50=dict(start_ms=FORWARD_MS, **forward(single)),
        events=opportunities,
    )


def report() -> None:
    data = dict(
        kalshi=kalshi_report(),
        outfox=venue_report(),
        pairs=pair_report(),
        assumptions=dict(
            shares=[10, 50],
            floor_usdc=MINIMUM,
            settlement_fee=FEE,
            high_fee=0.014,
            first_ack_ms=250,
            fox_lags_ms=[300, 600, 1000],
            own_fills_observed=False,
        ),
    )
    OUTPUT.with_suffix(".tmp").write_text(
        json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf8"
    )
    OUTPUT.with_suffix(".tmp").replace(OUTPUT)
    print(
        len(data["pairs"]["aligned_slots"]),
        "aligned blocks",
        len(data["pairs"]["events"]),
        "signals",
    )


if __name__ == "__main__":
    import argparse

    actions = {
        "report": report,
        "terms": save_terms,
        "ws": record,
        "rest": lambda: record(True),
        "kalshi": kalshi_capture,
        "settle": settle_book,
    }
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=actions)
    actions[parser.parse_args().action]()
