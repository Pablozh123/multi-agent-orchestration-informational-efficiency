"""Offline corroboration of already selected BTC PM buys by other public trades."""

from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
import json
from pathlib import Path
from statistics import median

from operations.analysis import updown_btc10_control as control
from operations.analysis.updown_pairs import eligible_blocks
from operations.analysis.updown_pm_prints import FRESH, GUARD, SOURCE, checksum, digest
from operations.analysis.updown_prints import amount
from operations.analysis.updown_ten import N

ROOT = Path("data/live/btc10_check_20261220/extended/data/live")
REPEAT = Path("data/results/updown_ten_repeat_20261220.json")
OUT = Path("data/results/updown_control_prints_20261220.json")
BEGIN, END = 1797732000, 1797735600


def parse(rows: list, markets: list, meta: dict) -> dict:
    tokens = {m[side]: [] for m in markets for side in ("up", "down")}
    errors = [e[0] for e in meta["errors"]]
    if len(tokens) != 2 * len(markets) or errors != sorted(errors):
        raise ValueError("Ambiguous tokens or connection boundaries")
    prev = epoch = 0
    for receipt, session, (token, stamp, side, p, q) in rows:
        if (
            type(receipt) is not int
            or receipt < prev
            or type(stamp) is not int
            or stamp <= 0
            or type(session) is not int
            or not epoch <= session <= len(errors)
            or token not in tokens
            or side not in ("BUY", "SELL")
        ):
            raise ValueError("Invalid PM print")
        tokens[token].append(
            (receipt, session, stamp, side, amount(p, price=True), amount(q))
        )
        prev, epoch = receipt, session
    return tokens


def inspect(e: dict, m: dict, meta: dict, rows: list) -> dict:
    decision = e["decision"]
    due = decision["t"] + 200
    end = due + 2000
    limit = amount(decision["pm_limit"], price=True)
    visible = e["trials"]["200ms"]["at_limit_shares"]
    if (
        e["trials"]["200ms"]["status"] != "observed"
        or visible < N
        or m["source"] != SOURCE
        or decision["market"] != m["slug"]
        or m["start"] != e["start"]
        or m["end"] - m["start"] != 60 * e["minutes"]
        or not 60_000 <= decision["t"] - m["start"] * 1000 < 62_000
        or not m["received_ms"] <= decision["t"] < end < m["end"] * 1000
    ):
        raise ValueError("Incompatible market or control")
    errors = [x[0] for x in meta["errors"]]
    epoch = bisect_right(errors, due)
    before = after = reported = False
    accepted = {}
    late = future = duplicates = 0
    for received, session, stamp, side, price, qty in rows:
        lag = received - stamp
        if session == epoch and 0 <= lag <= FRESH:
            before |= received < due
            after |= stamp > end
        if side != "BUY" or price > limit or not due <= stamp <= end:
            continue
        reported |= qty >= N
        if session != epoch or lag < 0 or lag > FRESH:
            late += lag > FRESH
            future += lag < 0
            continue
        key = (stamp, price, qty)
        if key in accepted:
            duplicates += 1
        else:
            accepted[key] = received
    covered = (
        before
        and after
        and bisect_right(errors, end + FRESH) == epoch
        and not meta["prints_capped"]
        and not meta["capped"]
    )
    if not covered:
        accepted.clear()
    singles = sorted((ts, r, p, q) for (ts, p, q), r in accepted.items() if q >= N)
    first = None
    if singles:
        stamp, received, p, q = singles[0]
        first = dict(
            after_arrival_ms=stamp - due,
            received_after_arrival_ms=received - due,
            price=float(p),
            quantity=float(q),
        )
    return dict(
        market=m["slug"],
        minutes=e["minutes"],
        side=decision["side"],
        arrival_ms=due,
        limit=float(limit),
        visible_signal=e["at_limit_shares"],
        visible_arrival=visible,
        reported_single=reported,
        covered=covered,
        checked_single=bool(singles),
        inner_single=any(due + GUARD <= t <= end - GUARD for t, *_ in singles),
        received_single=any(r <= end for _, r, _, _ in singles),
        checked_shares=float(sum(q for _, _, q in accepted)),
        checked_messages=len(accepted),
        single_messages=len(singles),
        first=first,
        duplicates=duplicates,
        late=late,
        future=future,
    )


def summary(rows: list) -> dict:
    counts = {
        k: sum(e[k] for e in rows)
        for k in (
            "reported_single",
            "covered",
            "checked_single",
            "inner_single",
            "received_single",
            "checked_messages",
            "single_messages",
            "duplicates",
            "late",
            "future",
        )
    }
    lags = [r["first"]["after_arrival_ms"] for r in rows if r["first"]]
    return dict(
        counts,
        modelled=len(rows),
        small_only_ge10=sum(
            not r["checked_single"] and r["checked_shares"] >= N for r in rows
        ),
        checked_shares=round(sum(r["checked_shares"] for r in rows), 6),
        median_visible_signal=median(r["visible_signal"] for r in rows)
        if rows
        else None,
        median_visible_arrival=median(r["visible_arrival"] for r in rows)
        if rows
        else None,
        median_first_ms=median(lags) if lags else None,
    )


def window(root: Path, d: dict, begin: int, end: int) -> dict:
    if not d["complete"] or (d["start"], d["end"], d["primary"], d["shares"]) != (
        begin,
        end,
        "200ms",
        N,
    ):
        raise ValueError("Incomplete or incompatible control period")
    expected = set(range(begin, end, 300))
    stamps = {int(k) for k in d["inputs"]}
    if (
        len(stamps) != len(expected)
        or {s // 300 * 300 for s in stamps} != expected
        or not stamps <= (eligible_blocks(root) or set())
    ):
        raise ValueError("Invalid block clocks")
    planned = {(s, 5) for s in expected} | {(s, 15) for s in expected if s % 900 == 0}
    if (
        len(d["events"]) != len(planned)
        or {(e["start"], e["minutes"]) for e in d["events"]} != planned
    ):
        raise ValueError("Missing or duplicate scheduled decision")
    selected = defaultdict(list)
    for e in d["events"]:
        if e["decision"]["status"] == "observed":
            if e["decision"]["side"] not in ("up", "down"):
                raise ValueError("Unknown PM side")
            selected[e["start"]].append(e)
    inputs, events = {}, []
    for stamp in sorted(stamps):
        s = str(stamp)
        folder = root / "updown" / s
        path = folder / "btc.json"
        check = d["inputs"][s]
        if (
            digest(root / "updown_timing" / f"{stamp}.json") != check["timing_sha256"]
            or digest(path) != check["sha256"]
        ):
            raise ValueError("Clock or market digest mismatch")
        block = json.loads(path.read_bytes())
        pm = block["pm"]
        trades = folder / "btc.pm.prints"
        if digest(trades) != pm["prints_sha256"]:
            raise ValueError("Corrupted PM prints")
        rows = json.loads(trades.read_bytes())
        if len(rows) != pm["prints"]:
            raise ValueError("Wrong print count")
        markets = block["markets"]
        by_slug = {m["slug"]: m for m in markets}
        feed = parse(rows, markets, pm)
        inputs[s] = dict(
            prints=pm["prints"],
            prints_sha256=pm["prints_sha256"],
            errors=len(pm["errors"]),
        )
        for e in selected[stamp // 300 * 300]:
            a = e["decision"]
            m = by_slug[a["market"]]
            events.append(inspect(e, m, pm, feed[m[a["side"]]]))
    result = dict(
        start=begin, end=end, inputs=inputs, events=events, all=summary(events)
    )
    for minutes in (5, 15):
        result[f"{minutes}m"] = summary([e for e in events if e["minutes"] == minutes])
    return result


def live_control() -> dict:
    if REPEAT.is_file():
        return json.loads(REPEAT.read_bytes())["live"]
    return control.analyse(ROOT, BEGIN, END)


def analyse() -> dict:
    first = json.loads(control.OUT.read_bytes())
    repeat = live_control()
    a = window(control.ROOT, first, control.BEGIN, control.END)
    b = window(ROOT, repeat, BEGIN, END)
    combined = a["events"] + b["events"]
    return dict(
        method="docs/project/BTC10_CONTROL_PRINTS_2026-12-20.md",
        holdout=a,
        repeat=b,
        control_sha256=digest(control.OUT),
        repeat_control_sha256=checksum(repeat),
        total=summary(combined),
        total_5m=summary([e for e in combined if e["minutes"] == 5]),
        total_15m=summary([e for e in combined if e["minutes"] == 15]),
    )


if __name__ == "__main__":
    result = analyse()
    OUT.write_text(
        json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    print(result["total"])
