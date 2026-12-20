"""Compare anonymous BTC Limitless Socket.IO books with recorded REST books."""

from __future__ import annotations

import argparse
from collections import Counter
from decimal import Decimal
from concurrent.futures import ThreadPoolExecutor
from collections.abc import Callable, Iterator
import gzip
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
import time

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

from operations.collectors.updown_clock import Anchor
from operations.collectors.updown_limitless import WS, frame
from operations.analysis.updown_prints import (
    Book,
    Levels,
    amount,
    book,
    audit,
    bracket,
    summary,
)
from operations.analysis.updown_reclock import timeline
from operations.analysis.updown_pairs import ask, depth, eligible_blocks, snapshots
from operations.analysis.updown_impulse import rows
from operations.analysis.updown_ten import START
from operations.collectors.updown_audit import validate_market

DATA = Path("data/live/btc10_stream")
RUN = Path("data/live/btc10_20261219")
LIVE = RUN / "data/live"
CAP = 4_000_000
MAX_TOTAL = 130_000_000
MODES = ("steady", "refresh", "diagnostic")
STRESS = "btc-updown-5m-1797728100"
LADDER = "btc-updown-5m-1797728700"
FOCUS = {"btc-updown-15m-1797717600", STRESS, LADDER}


def packet(event: dict, slugs: list[str]) -> list:
    slug = event["marketSlug"]
    version = event["version"]
    token = event["orderbook"]["tokenId"]
    if (
        slug not in slugs
        or type(version) is not int
        or not 0 <= version < 2**63
        or not isinstance(token, str)
        or not token.isdecimal()
        or len(token) > 80
        or not isinstance(event["timestamp"], str)
    ):
        raise ValueError("metadata")
    (_, stamp, asks, bids), _ = frame(event, dict(slug=slug, up=token, down=None))
    return ["book", slug, token, version, stamp, asks, bids]


def listen(
    ws, slugs: list[str], until: int, repeat: bool, clock: Callable = time.monotonic_ns
) -> Iterator[list]:
    due = until
    while clock() < until:
        now = clock()
        if now >= due:
            ws.send(
                "42/markets,"
                + json.dumps(["subscribe_market_prices", {"marketSlugs": slugs}])
            )
            yield [now, "subscribe"]
            due = now + 5_000_000_000 if repeat else until
        try:
            msg = ws.recv(timeout=0.5)
        except TimeoutError:
            continue
        now = clock()
        if now >= until or msg.startswith("41/markets"):
            return
        if msg == "2":
            ws.send("3")
        elif msg.startswith("0"):
            ws.send("40/markets,")
        elif msg.startswith("40/markets,"):
            due = now
        elif msg.startswith("42/markets,"):
            kind, event = json.loads(msg.partition(",")[2])
            if kind == "system":
                yield [now, "system"]
            elif kind in ("error", "exception"):
                yield [now, "rejected"]
                return
            elif kind == "orderbookUpdate":
                try:
                    row = packet(event, slugs)
                except (
                    KeyError,
                    IndexError,
                    ValueError,
                    TypeError,
                    OverflowError,
                ) as error:
                    slug = event.get("marketSlug") if isinstance(event, dict) else None
                    code = "crossed" if str(error) == "crossed book" else "invalid"
                    row = [code, slug if slug in slugs else None]
                yield [now, *row]


def record(start: int, ref: Anchor, repeat: bool) -> str:
    slugs = [f"btc-up-or-down-{n}-min-{start // (n * 60) * (n * 60)}" for n in (5, 15)]
    mode = "refresh" if repeat else "steady"
    target = DATA / f"{start}.{mode}.gz"
    until = ref.origin_ns + int(((start + 300) * 1000 - ref.utc_ms) * 1e6)
    count = size = 0
    status = "closed"
    with gzip.open(target, "xb", compresslevel=1) as out:
        try:
            with connect(
                WS,
                open_timeout=5,
                close_timeout=1,
                max_size=500_000,
                ping_interval=None,
            ) as ws:
                for row in listen(ws, slugs, until, repeat):
                    raw = (
                        json.dumps(row, separators=(",", ":"), allow_nan=False).encode()
                        + b"\n"
                    )
                    size += out.write(raw)
                    count += 1
                    if row[1] == "rejected":
                        status = "rejected"
                        break
                    if size >= CAP:
                        status = "cap"
                        break
        except (WebSocketException, OSError, ValueError, TypeError) as error:
            status = type(error).__name__
    info = dict(
        start=start,
        mode=mode,
        slugs=slugs,
        count=count,
        status=status,
        sha256=sha256(target.read_bytes()).hexdigest(),
        end_ns=time.monotonic_ns(),
    )
    target.with_suffix(".json").write_text(json.dumps(info))
    print(start, mode, count, status, flush=True)
    return status


def anchor() -> Anchor:
    latest = max((LIVE / "updown_timing/live").glob("*.json"))
    check = json.loads(latest.read_bytes())
    if not 0 <= time.monotonic_ns() - check["available_ns"] < 90_000_000_000:
        raise ValueError("Missing UTC reference")
    return Anchor(**check["anchor"])


def capture(extend: bool = False) -> None:
    DATA.mkdir(exist_ok=True, parents=True)
    first, end = (12, 48) if extend else (1, 12)
    print("start", START + first * 300, "end", START + end * 300, flush=True)
    with ThreadPoolExecutor(2) as pool:
        for block in range(first, end):
            start = START + 300 * block
            wait = start + 7 - anchor().ms() / 1000
            if wait < 0:
                continue
            time.sleep(wait)
            ref = anchor()
            used = sum(p.stat().st_size for p in DATA.glob("*.gz"))
            if used + 2 * (CAP + 100000) > MAX_TOTAL:
                raise ValueError("size cap")
            jobs = [pool.submit(record, start, ref, r) for r in (True, False)]
            for j in jobs:
                status = j.result()
                if status in ("rejected", "InvalidStatus", "cap"):
                    raise ValueError(status)


Track = list[tuple[int, Book | None]]


def socket_books(rows: list, market: dict, segment: str) -> tuple[Track, Track, dict]:
    """A same-version snapshot cannot renew an existing book for the main test."""
    strict, diagnostic = [], []
    counts = Counter()
    version = 0
    payload = None
    levels, times = set(), set()
    for t, kind, *data in rows:
        if kind == "system":
            continue
        if kind != "book":
            if not data or data[0] in (None, market["slug"]):
                counts[kind] += 1
                strict.append((t, None))
                diagnostic.append((t, None))
            continue
        slug, token, v, source, asks, bids = data
        if slug != market["slug"]:
            continue
        if token != market["up"]:
            raise ValueError("wrong token")
        a, b = (
            [(amount(p, price=True), amount(q)) for p, q in side]
            for side in (asks, bids)
        )
        state = tuple(a), tuple(b)
        levels.add(state)
        times.add(source)
        q = Book(source, t, segment, a, b)
        counts["books"] += 1
        if v == 0:
            counts["fallback"] += 1
            if version:
                continue
        elif v == version:
            counts["repeated"] += 1
            if state != payload:
                counts["version_collisions"] += 1
                strict.append((t, None))
        elif v < version:
            counts["reversed"] += 1
            continue
        else:
            counts["advanced"] += 1
            strict.append((t, q))
            version, payload = v, state
        diagnostic.append((t, q))
    counts.update(unique_books=len(levels), unique_stamps=len(times))
    return strict, diagnostic, dict(counts)


def ten_limit(levels: Levels) -> Decimal | None:
    n = Decimal(0)
    for p, q in levels:
        n += q
        if n >= 10:
            return p
    return None


def quantity(b: Book, field: str, limit: Decimal) -> Decimal:
    return sum(
        (
            q
            for p, q in getattr(b, field)
            if (p <= limit if field == "asks" else p >= limit)
        ),
        Decimal(0),
    )


def fresh(b: Book | None, t: int, tolerance: int) -> bool:
    return b is not None and b.request <= b.receipt <= t and t - b.request <= tolerance


def signal_depth(track: Track, case: dict, tolerance: int) -> list:
    """At decision, simulated LM release and the independent HTTP recheck."""
    limit = Decimal(str(case["dex_limit"]))
    field = "asks"
    if case["hedge_side"] == "Down":
        field, limit = "bids", 1 - limit
    result = []
    for delay in (0, case["release_ms"], case["recheck_receipt_ms"]):
        if delay is None:
            result.append(None)
            continue
        t = case["t"] + delay
        b = next((b for x, b in reversed(track) if x <= t), None)
        result.append(
            float(quantity(b, field, limit)) if fresh(b, t, tolerance) else None
        )
    return result


def coverage(rest: list[Book], track: Track, tolerance: int) -> dict:
    """Match each REST receipt with a book available then. Down uses mirrored YES bids."""
    c = Counter(sides_10=0, compared_10=0, full_10=0, partial_10=0, paired_books=0)
    total = Decimal(0)
    i = 0
    current = None
    for r in rest:
        while i < len(track) and track[i][0] <= r.receipt:
            current = track[i][1]
            i += 1
        if r.receipt - r.request > 500:
            c["slow_rest"] += 1
            continue
        c["fresh_rest"] += 1
        known = fresh(current, r.receipt, tolerance)
        if known:
            c["paired_books"] += 1
            two_sided = bool(r.asks and current.asks and r.bids and current.bids)
            c["paired_two_sided"] += two_sided
            c["same_best"] += (
                two_sided
                and r.asks[0][0] == current.asks[0][0]
                and r.bids[0][0] == current.bids[0][0]
            )
            c["identical_top8"] += r[3:] == current[3:]
        for field in ("asks", "bids"):
            limit = ten_limit(getattr(r, field))
            if limit is None:
                continue
            c["sides_10"] += 1
            if not known:
                continue
            c["compared_10"] += 1
            same = quantity(current, field, limit)
            total += min(same, 10)
            c["full_10"] += same >= 10
            c["partial_10"] += 0 < same < 10
    return dict(c, visible_quantity=float(total))


def read_signals(directory: Path, live: Path) -> tuple[tuple, dict]:
    """Use the parent replay's complete 15-minute batches without re-reading PM tapes."""
    cases, hashes = [], {}
    valid = eligible_blocks(live) or set()
    for i, path in enumerate(sorted(directory.glob("*.json"))):
        raw = path.read_bytes()
        item = json.loads(raw)
        stamps = item["stamps"]
        if (
            i >= 16
            or path.name != f"{i:02d}.json"
            or [(s - START) // 300 for s in stamps] != list(range(3 * i, 3 * i + 3))
            or set(item["valid"]) != valid.intersection(stamps)
        ):
            raise ValueError("invalid signal batch")
        for stamp in item["valid"]:
            for venue in ("updown", "updown_limitless/rest"):
                key = f"{venue}/{stamp}/btc.json"
                info = item["inputs"][key]
                if (
                    info["capped"]
                    or info["manifest"] != sha256((live / key).read_bytes()).hexdigest()
                ):
                    raise ValueError("signal manifest mismatch")
        for c in item["cases"]:
            if c["block"] not in item["valid"] or c["t"] // 300000 != c["block"] // 300:
                raise ValueError("signal outside valid block")
            cases.append(c)
        hashes[path.name] = sha256(raw).hexdigest()
    if not hashes or len({c["market"] for c in cases}) != len(cases):
        raise ValueError("missing or repeated signals")
    return tuple(cases), hashes


def ladder_stress(case: dict, market: dict, run: dict, settled: dict) -> dict:
    """Reprice the observed HTTP order after progressively dropping deeper levels."""
    if run["last_ms"] < case["recheck_receipt_ms"] or any(
        settled[k] not in ("Up", "Down") for k in ("pm", "lm")
    ):
        raise ValueError("unverified recheck or outcome")
    stages = []
    pm = case["shares"] * (settled["pm"] == case["side"].title()) - case["pm_cost"]
    for i in range(1, len(run["levels"]) + 1):
        levels = run["levels"][:i]
        n = min(case["shares"], depth(levels, case["dex_limit"]))
        hit = ask(dict(market, venue="limitless"), levels, n)
        if hit is None:
            raise ValueError("invalid stress level")
        net = pm + n * (settled["lm"] == case["hedge_side"]) - hit[0]
        stages.append(
            dict(shares=n, level=hit[1], cost_usd=hit[0], net_usd=round(net, 6))
        )
        if n == case["shares"]:
            break
    if not stages or stages[-1]["cost_usd"] != case["dex_cost"]:
        raise ValueError("HTTP repricing mismatch")
    return dict(
        pm=settled["pm"], lm=settled["lm"], pm_cost_usd=case["pm_cost"], stages=stages
    )


def snapshot_stress(case: dict, market: dict, snapshot: dict, settled: dict) -> dict:
    """Conditional payout if only the refreshed book's displayed quantity were obtainable."""
    now = case["recheck_receipt_ms"]
    if (
        settled["market_status"] != "RESOLVED"
        or settled["pm_closed"] is not True
        or any(settled[k] not in ("Up", "Down") for k in ("pm", "lm"))
        or snapshot["version"] <= 0
        or not case["release_ms"] <= snapshot["receipt_ms"] <= now
        or not now - 250 <= snapshot["source_ms"] <= snapshot["receipt_ms"]
    ):
        raise ValueError("unverified stress window or settlement")
    n = min(case["shares"], depth(snapshot["levels"], case["dex_limit"]))
    hit = ask(dict(market, venue="limitless"), snapshot["levels"], n) if n else None
    if hit is None:
        raise ValueError("no admissible snapshot trade")
    cost, _ = hit
    pm = case["shares"] * (settled["pm"] == case["side"].title()) - case["pm_cost"]
    wins = settled["lm"] == case["hedge_side"]
    http = pm + case["quantity"] * wins - case["dex_cost"]
    ws = pm + n * wins - cost
    return dict(
        pm=settled["pm"],
        lm=settled["lm"],
        pm_cost_usd=case["pm_cost"],
        http_shares=case["quantity"],
        http_cost_usd=case["dex_cost"],
        ws_shares=n,
        ws_cost_usd=cost,
        http_net_usd=round(http, 6),
        ws_net_usd=round(ws, 6),
        delta_usd=round(ws - http, 6),
    )


def focus_case(
    live: Path,
    case: dict,
    market: dict,
    rest: list[Book],
    errors: list[int],
    stream: dict,
) -> dict:
    """Post-hoc check of selected signals, including discarded raw fallback."""
    t = case["t"]
    down = case["hedge_side"] == "Down"
    i = max(i for i, r in enumerate(rest) if r.receipt <= t)

    def at_limit(b: Book) -> list:
        offers = [(1 - p, q) for p, q in b.bids] if down else b.asks
        return [
            (float(p), float(q))
            for p, q in offers
            if p <= Decimal(str(case["dex_limit"]))
        ]

    def linked(a: Book, b: Book) -> bool:
        return (
            at_limit(a) == at_limit(b)
            and b.receipt - a.receipt <= 500
            and not any(a.receipt <= e <= b.receipt for e in errors)
        )

    lo = hi = i
    while lo and linked(rest[lo - 1], rest[lo]):
        lo -= 1
    while hi + 1 < len(rest) and linked(rest[hi], rest[hi + 1]):
        hi += 1
    result = dict(
        initial_receipt_ms=rest[i].receipt - t,
        rest_limit_run=dict(
            levels=at_limit(rest[i]),
            observations=hi - lo + 1,
            first_ms=rest[lo].receipt - t,
            last_ms=rest[hi].receipt - t,
            max_gap_ms=max(
                (rest[j].receipt - rest[j - 1].receipt for j in range(lo + 1, hi + 1)),
                default=0,
            ),
        ),
    )
    for k, records in stream.items():
        raw = []
        for e in records:
            if e[1:3] != ["book", market["slug"]]:
                continue
            receipt, _, _, _, v, source, asks, bids = e
            levels = [(round(1 - p, 3), q) for p, q in bids] if down else asks
            raw.append(
                dict(
                    receipt_ms=receipt - t,
                    source_ms=source - t,
                    version=v,
                    price=levels[0][0] if levels else None,
                    levels=[(p, q) for p, q in levels if p <= case["dex_limit"]],
                    depth=depth(levels, case["dex_limit"]),
                )
            )
        result[k] = dict(
            before=[r for r in raw if r["receipt_ms"] <= 0][-2:],
            after=[r for r in raw if r["receipt_ms"] > 0][:1],
        )
    path = live / "updown" / str(case["block"]) / "btc.json"
    pm = json.loads(path.read_bytes())
    token = next(m[case["side"]] for m in pm["markets"] if m["slug"] == case["market"])
    frames = rows(path.with_suffix(".pm.gz"), pm["pm"], (t - 150, t + 300))
    result["pm_hash"] = pm["pm"]["sha256"]
    result["pm"] = []
    for at, quotes in snapshots(frames, Counter(), 0):
        if at in (t, t + 200) and token in quotes:
            receipt, levels, _, _, expires, _ = quotes[token]
            result["pm"].append(
                dict(
                    at_ms=at - t,
                    receipt_ms=receipt - t,
                    source_ms=expires - 100 - t,
                    age_ms=at - (expires - 100),
                    depth=depth(levels, case["pm_limit"]),
                )
            )
    return result


def signal_counts(signals: list[dict]) -> dict:
    result = dict(total=len(signals), covered=sum(s["covered"] for s in signals))
    for k in MODES:
        depths = [s[k] for s in signals if s["covered"]]
        result[k] = dict(
            known=[sum(d[i] is not None for d in depths) for i in range(3)],
            full=[sum((d[i] or 0) >= 10 for d in depths) for i in range(3)],
        )
    return result


def read_socket(path: Path, timing: dict) -> tuple[list, dict]:
    info = json.loads(path.read_bytes())
    start, mode = path.stem.split(".")
    if (
        info["start"] != int(start)
        or mode != info["mode"]
        or timing["until"] != int(start) + 300
    ):
        raise ValueError("wrong block")
    raw = path.with_suffix(".gz").read_bytes()
    if sha256(raw).hexdigest() != info["sha256"]:
        raise ValueError("socket hash mismatch")
    anchor = timing["anchor"]
    convert = timeline(anchor, timing["applied_probes"])
    data = []
    total = 0
    with gzip.open(path.with_suffix(".gz")) as tape:
        for i, line in enumerate(tape):
            total += len(line)
            if total > CAP + 4096:
                raise ValueError("size cap exceeded")
            ns, *event = json.loads(line)
            t = convert(int(anchor["utc_ms"] + (ns - anchor["origin_ns"]) / 1e6))
            if (i and t < data[-1][0]) or not int(start) * 1000 <= t < timing[
                "until"
            ] * 1000 + 100:
                raise ValueError("invalid receipt")
            data.append([t, *event])
    if len(data) != info["count"]:
        raise ValueError("socket count mismatch")
    return [e for e in data if e[0] < timing["until"] * 1000], info


def analyse(
    data: Path = DATA, live: Path = RUN / "forward/data/live", cases: tuple = ()
) -> dict:
    """Count the same market's successive observations, never as distinct fills."""
    root = live / "updown_limitless"
    valid = eligible_blocks(live)
    blocks = {}
    totals = {k: Counter() for k in MODES}
    duration = {n: {k: Counter() for k in MODES} for n in ("5m", "15m")}
    quality = {k: Counter() for k in ("steady", "refresh")}
    lag = {k: [] for k in quality}
    public = {n: [] for n in duration}
    checks = {"rest": [], "steady": []}
    hashes = {}
    audits = {}
    keys = (
        "block",
        "t",
        "status",
        "ordered_strikes",
        "lm_strike",
        "dex_limit",
        "hedge_side",
        "release_ms",
        "initial_lm_depth",
        "rechecked_lm_depth",
        "recheck_receipt_ms",
    )
    signals = {
        c["market"]: dict(covered=False, **{k: c[k] for k in keys}) for c in cases
    }
    for path in sorted(data.glob("*.steady.json")):
        start = int(path.stem.split(".")[0])
        segment = next((s for s in valid if s // 300 == start // 300), None)
        if segment is None:
            blocks[start] = dict(status="no_eligible_rest")
            continue
        timing = json.loads((live / "updown_timing" / f"{segment}.json").read_bytes())
        file = root / "rest" / str(segment) / "btc.json"
        meta = json.loads(file.read_bytes())
        report = meta["limitless"]
        if report["transport"] != "rest" or report["capped"]:
            raise ValueError("incomplete REST segment")
        result = blocks[start] = dict(rest_hash=report["sha256"], markets={})
        stream = {}
        for k in quality:
            stream[k], result[k] = read_socket(data / f"{start}.{k}.json", timing)
        rest = {m["up"]: [] for m in meta["markets"]}
        tokens = {m["up"]: m["down"] for m in meta["markets"]}
        for recv, _, (up, down) in rows(file.with_suffix(".limitless.gz"), report):
            if tokens.get(up[0]) != down[0]:
                raise ValueError("mismatched tokens")
            rest[up[0]].append(book(up, down, recv, str(segment)))
        for m in meta["markets"]:
            validate_market(m)
            slug = m["slug"]
            if slug not in audits:
                audits[slug] = audit(root, slug, hashes, m["strike_text"])
            state, events = audits[slug]
            n = "5m" if m["end"] - m["start"] == 300 else "15m"
            events = [
                e
                for e in events
                if state == "complete" and start * 1000 <= e.at < (start + 300) * 1000
            ]
            public[n].extend(events)
            observed = rest[m["up"]]
            errors = [e[0] for e in report["errors"] if len(e) < 4 or e[3] == slug]
            item = result["markets"][slug] = dict(
                accepted=len(observed),
                unique_rest=len({(tuple(r.asks), tuple(r.bids)) for r in observed}),
                errors=len(errors),
                audit=state,
                prints=len(events),
            )
            checks["rest"].extend(bracket(slug, events, observed, errors, 0))
            signal = signals.get(m["external_slug"])
            if signal and signal["block"] == segment:
                if signal["lm_strike"] != m["strike_text"]:
                    raise ValueError("mismatched signal strike")
                signal["covered"] = True
                if m["external_slug"] in FOCUS:
                    case = next(c for c in cases if c["market"] == m["external_slug"])
                    signal.update(
                        pm_limit=case["pm_limit"],
                        request_age_ms=case["request_age_ms"],
                        recheck_request_ms=case["recheck_request_ms"],
                        detail=focus_case(live, case, m, observed, errors, stream),
                    )
                    if case["market"] in (STRESS, LADDER) and state == "complete":
                        settled = json.loads((root / f"{slug}.audit.json").read_bytes())
                        if case["market"] == STRESS:
                            snapshot = signal["detail"]["refresh"]["after"][0]
                            signal["stress"] = snapshot_stress(
                                case, m, snapshot, settled
                            )
                        else:
                            signal["stress"] = ladder_stress(
                                case, m, signal["detail"]["rest_limit_run"], settled
                            )
            else:
                signal = None
            for k, records in stream.items():
                strict, diag, count = socket_books(records, m, str(start))
                lag[k].extend(e[0] - e[5] for e in records if e[1:3] == ["book", slug])
                if signal:
                    signal[k] = signal_depth(strict, signal, 500)
                    if k == "refresh":
                        signal["diagnostic"] = signal_depth(diag, signal, 250)
                item[k] = count
                quality[k].update(count)
                item[k + "_10"] = coverage(observed, strict, 500)
                if k == "steady":
                    quotes = [b for _, b in strict if b and b.request <= b.receipt]
                    if any(a.request > b.request for a, b in zip(quotes, quotes[1:])):
                        raise ValueError("nonmonotonic quote times")
                    gaps = [
                        ts for ts, b in strict if b is None or b.request > b.receipt
                    ]
                    checks[k].extend(bracket(slug, events, quotes, gaps, 0))
                else:
                    item["diagnostic_10"] = coverage(observed, diag, 250)
            for k in MODES:
                totals[k].update(item[k + "_10"])
                duration[n][k].update(item[k + "_10"])
    if not blocks:
        raise ValueError("no socket captures")
    for groups in [totals, *duration.values()]:
        for c in groups.values():
            c["visible_quantity"] = round(c["visible_quantity"], 6)
            c["coverage_pct"] = (
                round(100 * c["compared_10"] / c["sides_10"], 4)
                if c["sides_10"]
                else None
            )
            c["full_pct"] = (
                round(100 * c["full_10"] / c["compared_10"], 4)
                if c["compared_10"]
                else None
            )
    return dict(
        blocks=blocks,
        markets=len(audits),
        audits=Counter(a[0] for a in audits.values()),
        hashes=hashes,
        quality=quality,
        receipt_minus_event_ms={
            k: dict(median=median(v) if v else None, negative=sum(t < 0 for t in v))
            for k, v in lag.items()
        },
        ten=totals,
        ten_by_duration=duration,
        signals=signals,
        public={
            n: dict(
                prints=len(events),
                shares=float(sum(e.shares for e in events)),
                prints_ge10=sum(e.shares >= 10 for e in events),
                buys=sum(e.direction == "Buy" for e in events),
                buy_shares=float(sum(e.shares for e in events if e.direction == "Buy")),
                buys_ge10=sum(e.direction == "Buy" and e.shares >= 10 for e in events),
            )
            for n, events in public.items()
        },
        by_strike={
            name: signal_counts(
                [s for s in signals.values() if s["ordered_strikes"] is ordered]
            )
            for name, ordered in (("ordered", True), ("unordered", False))
        },
        prints={k: summary(v) for k, v in checks.items()},
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--capture", action="store_true")
    mode.add_argument("--extend", action="store_true")
    mode.add_argument("--signals", action="store_true")
    args = parser.parse_args()
    if args.capture or args.extend:
        capture(args.extend)
    else:
        if args.signals:
            live = RUN / "extended/data/live"
            cases, inputs = read_signals(RUN / "signals", live)
            result = analyse(live=live, cases=cases)
            result["signal_inputs_sha256"] = inputs
        else:
            result = analyse()
        Path("data/results/updown_lm_stream_20261219.json").write_text(
            json.dumps(result, indent=2, allow_nan=False) + "\n"
        )
        print(result["markets"], result["quality"], result["ten"])
