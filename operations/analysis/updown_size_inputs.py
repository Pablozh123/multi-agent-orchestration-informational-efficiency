"""Attach settlement only after quote selection. Do not pool archive and live rounds."""

from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import time

import pyarrow.parquet as pq

from operations.analysis import updown_offset_replay as replay
from operations.analysis.updown_offset_live import inspect_slot
from operations.analysis.updown_pairs import delayed
from operations.analysis.updown_reclock import digest
from operations.analysis.updown_size_books import CACHE, RULE, WAITS
from operations.collectors import updown_size_history as extra
from operations.collectors.updown_offset_capture import BASE, slots


def verify(item: dict, control: dict | None) -> None:
    sig = item["signal"]
    if control is None:
        if item["status"] != "gap" or sig is not None:
            raise ValueError("Changed archive coverage")
        return
    d = control["decision"]
    if item["status"] == "gap" or (sig is None) != ("t" not in d):
        raise ValueError("Changed signal existence")
    if sig and (sig["t"], sig["side"], sig["cap"]) != (
        d["t"],
        d["side"],
        d["pm_limit"],
    ):
        raise ValueError("Changed baseline selection")


def historical(key: str) -> tuple[list, list, dict]:
    if key == "holdout":
        from operations.collectors import updown_depth_history as source
    else:
        source = {"original": replay, "earlier": extra}[key]
    info = json.loads((source.ROOT / "manifest.json").read_bytes())
    roster = source.ROOT / replay.MARKETS
    if digest(roster) != info["markets_sha256"] or info["revision"] != replay.REVISION:
        raise ValueError("Market roster changed")
    winners = {
        e["market_slug"]: e["winning_outcome"]
        for e in pq.read_table(
            roster, columns=["market_slug", "winning_outcome"]
        ).to_pylist()
    }
    baseline = json.loads(replay.OUT.read_bytes())
    controls = {e["start"]: e for e in baseline["events"]}
    seen = set()
    items, fast = [], []
    counts = Counter()
    hashes = {}
    for day in source.DAYS:
        path = CACHE / f"{day}.json"
        data = json.loads(path.read_bytes())
        if (
            data["source"]
            != source.FILES[f"l2/date=2026-08-{day:02d}/part-0.parquet"][1]
        ):
            raise ValueError("Mismatched archive")
        hashes[day] = digest(path)
        for row in data["items"]:
            s = row["start"]
            if (
                s in seen
                or s not in source.STARTS
                or datetime.fromtimestamp(s, timezone.utc).day != day
            ):
                raise ValueError("Invalid round")
            seen.add(s)
            if key == "holdout" and (source.ROOT / "issues30" / f"{s}.json").is_file():
                counts["contract_issue"] += 1
                continue
            c = source.market(s)
            a = replay.attach({}, c, winners[c["slug"]])
            if key == "original":
                verify(row, controls.get(s))
                if s in controls and controls[s]["settlement"]["winner"] != c["winner"]:
                    raise ValueError("Baseline payout differs")
            counts[row["status"]] += 1
            counts[c["check"]] += 1
            counts["missing_archive_payout"] += a["settlement"]["archive"] is None
            base = dict(start=s, winner=c["winner"].lower(), rate=RULE["rate"])
            if row["signal"]:
                items.append(dict(base, signal=row["signal"]))
            if row["fast"]:
                fast.append(dict(base, signal=row["fast"]))
            if row["signal"] and row["fast"]:
                counts["earlier_decision"] += row["fast"]["t"] < row["signal"]["t"]
                counts["changed_side"] += row["fast"]["side"] != row["signal"]["side"]
    if seen != set(source.STARTS):
        raise ValueError("Missing scheduled start")
    return (
        items,
        fast,
        dict(
            scheduled=len(seen),
            twap_seconds=30 if key == "holdout" else 60,
            counts=counts,
            cache_sha256=hashes,
            revision=info["revision"],
            roster_sha256=info["markets_sha256"],
        ),
    )


def live_signal(event: dict, tape: dict, market: dict) -> dict:
    if market["minimum"] != RULE["minimum"]:
        raise ValueError("Unexpected order minimum")
    d = event["decision"]
    t, token = d["t"], market[d["side"]]
    arrivals = {}
    for wait in WAITS:
        if wait % 50 == 0:
            _, q = delayed(tape, t, token, wait)
            arrivals[str(wait)] = q[5] if q is not None else None
    return dict(
        t=t,
        side=d["side"],
        cap=d["pm_limit"],
        offers=tape[t][token][5],
        arrivals=arrivals,
    )


def live() -> tuple[list, dict]:
    events = []
    states = Counter()
    now = int(time.time())
    for s in slots():
        if now < s + 80:
            break
        tape = defaultdict(dict)
        status, event = inspect_slot(BASE, s, tape=tape)
        states[status] += 1
        if event and "t" in event["decision"]:
            m = json.loads((BASE / str(s) / "btc.json").read_bytes())["markets"][0]
            events.append(
                dict(
                    start=s,
                    winner=event["settlement"]["winner"].lower(),
                    rate=event["rate"],
                    signal=live_signal(event, tape, m),
                )
            )
    return events, dict(
        as_of=now, states=states, due=states.total(), scheduled=len(slots())
    )
