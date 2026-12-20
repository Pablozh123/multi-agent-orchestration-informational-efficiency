"""Replay complete sets and ordered-strike pairs. All timestamps on the receipt clock."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from bisect import bisect_right
import hashlib
import json
from pathlib import Path
from math import isclose

from operations.analysis.updown_impulse import rows

STEP = 50
SIZES = (10, 50, 100)
# PM total latency, extra network and processing on the other venue
DELAYS = ((100, 0), (150, 0), (200, 50), (350, 200), (500, 350), (1000, 850))
ROOT = Path("data/live")


def compatible(up: dict, down: dict) -> bool:
    if up["end"] != down["end"] or up["source"] != down["source"]:
        return False
    if up is down:
        return True
    return None not in (up["strike"], down["strike"]) and (
        up["strike"] <= down["strike"] or isclose(up["strike"], down["strike"], rel_tol=1e-12))


def ask(m: dict, levels: list, size: int) -> tuple | None:
    """Return total cost and worst consumed ask. No extrapolation beyond level 8."""
    if size < (m["minimum"] or 0):
        return None
    remaining, gross, fee = size, 0., 0.
    for p, available in levels:
        take = min(remaining, available)
        gross += take * p
        fee += take * m["rate"] * p * (1-p)
        remaining -= take
        if remaining <= 1e-9:
            if gross < m.get("minimum_notional", 1.) - 1e-9:
                return None
            if m["venue"] != "pm":
                fee = gross * m["rate"] * (1 - gross / size)
            return round(gross + round(fee, 5), 8), p
    return None


def depth(levels: list, limit: float | None) -> float:
    return round(sum(n for p, n in levels if limit is not None and p <= limit), 6)


def below_minimum(quote: tuple, limit: float, size: int) -> bool:
    """A better price can push the displayed cost below a pre-trade notional floor."""
    return quote[0] is None and len(quote) > 5 and depth(quote[5], limit) >= size


def snapshots(frames: Iterable, audit: Counter, offset: int = 600, *, step_ms: int = STEP) -> Iterator:
    """No carry beyond EOF. Invalidate lagged updates, locked books and reconnects."""
    if step_ms <= 0:
        raise ValueError("Expected a positive sampling interval")
    state = {}
    tick = epoch = None
    for now, session, updates in frames:
        audit["frames"] += 1
        if tick is None:
            tick = ((now + step_ms - 1) // step_ms) * step_ms
        while tick < now:
            yield tick, {k: v for k, v in state.items() if tick <= v[4]}
            tick += step_ms
        if session != epoch:
            state.clear()
            epoch = session
        for token, stamp, asks, bids, *request in updates:
            if stamp is not None and not 0 <= now + offset - stamp <= 100:
                audit["lagged_token_updates"] += 1
                state.pop(token, None)
            elif asks and bids and asks[0][0] <= bids[0][0]:
                audit["locked_token_updates"] += 1
                state.pop(token, None)
            else:
                valid_until = stamp - offset + 100 if stamp is not None else request[0] + 500
                state[token] = (now, asks, session, request[0] if request else None,
                                valid_until, bids[0] if bids else None)
    if tick is not None and tick == now:
        yield tick, {k: v for k, v in state.items() if tick <= v[4]}


def delayed(tape: dict, t: int, token: str, delay: int) -> tuple:
    original = tape[t][token]
    due = t + delay
    quote = tape.get(due, {}).get(token)
    if quote is None or original[2] != quote[2]:
        return due, None
    if len(quote) <= 3 or quote[3] is None:
        return due, quote
    # REST: require an independent request begun after the putative arrival.
    for extra in range(STEP, 1001, STEP):
        quote = tape.get(due + extra, {}).get(token)
        if not quote or quote[2] != original[2] or quote[3] is None:
            return due, None
        if quote[3] >= due:
            return due + extra, quote
    return due, None


def sequential(tape: dict, t: int, dex: str, pm: str, delay: int, q: int) -> dict:
    """Stress: price a hedge only after the independent DEX request returns."""
    observed, x = delayed(tape, t, dex, delay)
    result = dict(net=None, recheck_ms=observed-t, hedge_ms=observed-t+200)
    if x is None or x[0] is None or x[1] > tape[t][dex][1]:
        return result
    result.update(dex_cost=x[0], request_ms=x[3]-t, receipt_ms=x[4]-t)
    y = tape.get(observed+200, {}).get(pm)
    if y and y[2] == tape[t][pm][2] and y[0] is not None:
        result.update(net=round(q-x[0]-y[0], 6), pm_cost=y[0])
    return result


def execution(tape: dict, t: int, a: str, b: str, da: int, db: int, q: int) -> tuple:
    """Individual limits fixed at signal. Missing observations never certify a fill."""
    costs = []
    partial_dex = False
    for token, delay in ((a, da), (b, db)):
        original = tape[t][token]
        _, quote = delayed(tape, t, token, delay)
        if quote is None or below_minimum(quote, original[1], q):
            return "unknown", None
        if quote[0] is not None and quote[1] <= original[1]:
            costs.append(quote[0])
        elif len(quote) > 5 and quote[3] is not None and depth(quote[5], original[1]) > 0:
            partial_dex = True
    if len(costs) == 2:
        return "pair", round(q - sum(costs), 6)
    if not costs and partial_dex:
        return "unknown", None
    return ("single", -costs[0]) if costs else ("miss", 0.)


def streams(frames: Iterable, errors: list, markets: list, isolate: bool) -> Iterator:
    """Independent REST requests can fail on just one slug. Global failures reset all."""
    if not isolate:
        yield [e[0] for e in errors], frames
        return
    by_token = defaultdict(list)
    for now, _, updates in frames:
        by_token[updates[0][0]].append((now, updates))
    for market in markets:
        times = [e[0] for e in errors if len(e) < 4 or e[3] == market["slug"]]
        yield times, [(now, bisect_right(times, now), data) for now, data in by_token[market["up"]]]


def read_block(path: Path, venue: str, market_map: dict, tape: dict, sources: dict, offset: int,
               isolate: bool = False) -> None:
    manifest = json.loads(path.read_text())
    report = manifest[venue]
    markets = manifest["markets"]
    audit = Counter()
    sources[path.as_posix()] = dict(sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                                    tape_sha256=report["sha256"], errors=len(report["errors"]),
                                    capped=report["capped"], audit=audit)
    for m in markets:
        m.update(venue=venue)
        if venue == "pm" and m["strike"] is None:
            proof = ROOT / "updown_strikes" / (m["slug"] + ".json")
            if proof.exists():
                verified = json.loads(proof.read_text())
                if any(verified[k] != m[k] for k in ("up", "down", "source", "start", "end", "slug")):
                    raise ValueError("inconsistent strike confirmation")
                m.update(strike=verified["strike"], strike_at=verified["received_ms"])
                sources[path.as_posix()].setdefault("strike_proofs", {})[m["slug"]] = (
                    hashlib.sha256(proof.read_bytes()).hexdigest())
        for label in ("up", "down"):
            market_map[m[label]] = m
    frames = rows(path.with_suffix(f".{venue}.gz"), report)
    if isolate and report.get("transport") != "rest":
        raise ValueError("Only REST books support isolated failures")
    for errors, segment in streams(frames, report["errors"], markets, isolate):
        for t, quotes in snapshots(segment, audit, offset):
            for token, (now, levels, session, request, _, bid) in quotes.items():
                m = market_map[token]
                if (t < m["received_ms"] or t + offset >= m["end"] * 1000
                        or bisect_right(errors, t) != session):
                    continue
                for q in tape:
                    cost, limit = ask(m, levels, q) or (None, None)
                    tape[q][t][token] = (cost, limit, (path.name, path.parent.name, session), request, now, levels, bid)


def scan(tape: dict, markets: list, q: int, summary: dict, details: list, seen: set, offset: int = 600) -> None:
    for u in markets:
        for d in markets:
            if not compatible(u, d) or "pm" not in (u["venue"], d["venue"]):
                continue
            a, b = u["up"], d["down"]
            if u["venue"] == d["venue"]:
                kind = "complete" if a == d["up"] else "ordered"
            else:
                kind = "cross_equal" if isclose(u["strike"], d["strike"], rel_tol=1e-12) else "cross_ordered"
            group = summary.setdefault(f"{kind}_{q}", dict(visible=0, full=0, positive=0,
                                        best=None, first_signals=0, delays={}, all_quotes={}))
            for t in sorted(tape):
                x, y = tape[t].get(a), tape[t].get(b)
                if u is not d and t < max(u.get("strike_at", 0), d.get("strike_at", 0)):
                    continue
                if x is None or y is None or t + offset + 2000 >= u["end"] * 1000:
                    continue
                group["visible"] += 1
                if x[0] is None or y[0] is None:
                    continue
                group["full"] += 1
                edge = round(q - x[0] - y[0], 6)
                if group["best"] is None or edge > group["best"]["net"]:
                    group["best"] = dict(net=edge, t=t, up=u["slug"], down=d["slug"],
                                         usd=[x[0], y[0]], ages_ms=[t-x[4], t-y[4]])
                if edge <= .0001:
                    continue
                group["positive"] += 1
                first = (a, b, q) not in seen
                limit_costs = [q*p*(1+m["rate"]*(1-p)) for p, m in ((x[1], u), (y[1], d))]
                limit_net = round(q - sum(limit_costs), 6)
                strict = limit_net > .0001 and (a, b, q, "strict") not in seen
                signal = dict(kind=kind, q=q, t=t, net=edge, up=u["slug"], down=d["slug"],
                              remaining_s=(u["end"]*1000-t-offset)/1000, strikes=[u["strike"], d["strike"]],
                              cost=[x[0], y[0]], limits=[x[1], y[1]], ages_ms=[t-x[4], t-y[4]],
                              net_at_limits=limit_net, max_leg_at_limit=round(max(limit_costs), 6), results={})
                if strict:
                    seen.add((a, b, q, "strict"))
                    group.setdefault("strict_first", []).append(signal)
                if first:
                    seen.add((a, b, q))
                    group["first_signals"] += 1
                    details.append(signal)
                if first or strict:
                    if len(x) > 5 and len(y) > 5:
                        signal["request_ages_ms"] = [t-v[3] if v[3] is not None else None for v in (x, y)]
                        signal["depth_at_limit"] = [depth(v[5], v[1]) for v in (x, y)]
                        signal["rechecks"] = []
                        for token, m, v in ((a, u, x), (b, d, y)):
                            wait = 200 if m["venue"] == "pm" else m["delay_ms"] + 50
                            due, quote = delayed(tape, t, token, wait)
                            signal["rechecks"].append(None if quote is None else dict(
                                due_ms=due-t, received_ms=quote[4]-t, depth=depth(quote[5], v[1]),
                                cost=quote[0]))
                    if kind.startswith("cross"):
                        dex, pm_token, lag = (a, b, u["delay_ms"]) if u["venue"] == "limitless" else (
                            b, a, d["delay_ms"])
                        signal["sequential"] = sequential(tape, t, dex, pm_token, lag+50, q)
                for pm, extra in DELAYS:
                    du, dd = (pm if m["venue"] == "pm" else m["delay_ms"] + extra for m in (u, d))
                    outcome, net = execution(tape, t, a, b, du, dd, q)
                    signal["results"][pm] = [du, dd, outcome, net]
                    group["all_quotes"].setdefault(pm, Counter())[outcome] += 1
                    if pm == 200 and outcome == "pair" and net > group.get(
                            "best_later_pair_200", {}).get("delayed_net", 0):
                        group["best_later_pair_200"] = dict(
                            signal, delayed_net=net)
                    if not first:
                        continue
                    result = group["delays"].setdefault(pm, Counter())
                    result[outcome] += 1
                    if net is not None:
                        result["floor_if_observed"] = round(result["floor_if_observed"] + net, 6)


def eligible_blocks(root: Path) -> set[int] | None:
    """Anchored blocks require the closing independent check before use."""
    directory = root / "updown_timing"
    if not directory.exists():
        return None
    valid = set()
    for path in directory.glob("*.json"):
        item = json.loads(path.read_bytes())
        t = int(path.stem)
        if item["start"] != t or item["until"] != (t // 300 + 1) * 300:
            raise ValueError("Inconsistent block timing")
        correction = item["end_minus_anchor_ms"]
        if correction is not None and abs(correction) <= 10:
            valid.add(t)
    return valid


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    valid = eligible_blocks(ROOT)
    parser.add_argument("--clock-ms", type=int, default=600 if valid is None else 0)
    offset = parser.parse_args().clock_ms
    inputs = defaultdict(list)
    for folder, venue in [("updown", "pm"), ("updown_limitless/rest", "limitless")]:
        for path in sorted((ROOT / folder).glob("*/*.json")):
            if valid is not None and int(path.parent.name) not in valid:
                continue
            inputs[int(path.parent.name) // 300, path.stem].append((path, venue))
    sources, summary, details, seen = {}, {}, [], set()
    for key, paths in sorted(inputs.items()):
        if not any(v == "pm" for _, v in paths):
            continue
        tape, market_map = {q: defaultdict(dict) for q in SIZES}, {}
        for path, venue in paths:
            read_block(path, venue, market_map, tape, sources, offset)
        markets = [m for token, m in market_map.items() if token == m["up"]]
        for q in SIZES:
            scan(tape[q], markets, q, summary, details, seen, offset)
        print(key, len(tape[10]), len(details), flush=True)
    result = dict(clock_ms=offset, sources=sources, summary=summary, signals=details)
    suffix = f"_{offset}" if offset != 600 else ""
    Path(f"data/results/updown_pairs{suffix}.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
