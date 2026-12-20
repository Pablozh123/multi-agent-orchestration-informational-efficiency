"""Single public BUYs after the original ten-share decision, with no fill selection."""

from collections import Counter
from datetime import datetime, timezone
import json
from math import isfinite
from pathlib import Path

from operations.analysis import updown_offset_prints as archive
from operations.analysis.updown_offset_prints import Trade
from operations.analysis.updown_reclock import digest

SIZES = (5, 10, 20, 25, 50, 100, 200, 250, 500, 1000)
WINDOWS = (250, 2000)
OUT = Path("data/results/updown_size_prints_20261220.json")


def maxima(event: dict, trades: list[Trade]) -> dict:
    start = event["start"]
    d = event["decision"]
    target = {"down": "no", "up": "yes"}.get(d["side"])
    if (
        not target
        or start not in archive.STARTS
        or event["minutes"] != 5
        or d["market"] != f"btc-updown-5m-{start}"
        or type(d["t"]) is not int
        or not 60000 <= d["t"] - start * 1000 < 62000
        or not 0 < d["pm_limit"] < 1
    ):
        raise ValueError("invalid ten-share signal")
    due = (d["t"] + 200) * 1000
    window = [p for p in trades if due <= p.ts <= due + 2000000]
    result = dict(
        start=start,
        token=target,
        status=event["trials"]["200ms"]["status"],
        any_print=bool(window),
    )
    buys = [
        p
        for p in window
        if p.outcome == target and p.side == "BUY" and p.price <= d["pm_limit"]
    ]
    for ms in WINDOWS:
        end = due + ms * 1000
        sizes = dict(reported=0, received=0, fresh=0, fresh_received=0)
        for p in buys:
            if p.ts > end:
                continue
            if not isfinite(p.size) or p.size <= 0:
                raise ValueError("invalid trade size")
            received = p.ts <= p.received <= end
            fresh = 0 <= p.received - p.ts <= archive.FRESH_US
            sizes["reported"] = max(sizes["reported"], p.size)
            if received:
                sizes["received"] = max(sizes["received"], p.size)
            if fresh:
                sizes["fresh"] = max(sizes["fresh"], p.size)
                if received:
                    sizes["fresh_received"] = max(sizes["fresh_received"], p.size)
        result[f"{ms}ms"] = sizes
    return result


def summary(rows: list[dict]) -> dict:
    n = len(rows)
    if not n or len({r["start"] for r in rows}) != n:
        raise ValueError("empty sample or duplicate signal")
    result = dict(
        signals=n,
        statuses=Counter(r["status"] for r in rows),
        without_prints=sum(not r["any_print"] for r in rows),
    )
    for ms in WINDOWS:
        key = f"{ms}ms"
        result[key] = {}
        for size in SIZES:
            counts = result[key][str(size)] = {}
            for metric in rows[0][key]:
                hits = sum(r[key][metric] >= size for r in rows)
                counts[metric] = hits
                counts[metric + "_pct"] = round(100 * hits / n, 3)
    return result


def analyse() -> dict:
    hashes = {k: v[1] for k, v in archive.FILES.items() if k.startswith("l2/")}
    control = json.loads(archive.CONTROL.read_bytes())
    events = archive.verify_control(control, hashes)
    frozen = [e for e in events if "t" in e["decision"]]
    rows = []
    with archive.open_read() as db:
        for day in archive.DAYS:
            sample = [
                e
                for e in frozen
                if datetime.fromtimestamp(e["start"], timezone.utc).day == day
            ]
            name = f"trades/date=2026-08-{day}/part-0.parquet"
            path = archive.ROOT / name
            hashes[name] = digest(path)
            if hashes[name] != archive.FILES[name][1]:
                raise ValueError("trade digest mismatch")
            tape = archive.load_day(db, path, {e["start"] for e in sample})
            rows.extend(maxima(e, tape.get(e["start"], [])) for e in sample)
    if len(rows) != len(frozen):
        raise ValueError("missing scheduled signal")
    return dict(
        revision=archive.REVISION,
        control_sha256=digest(archive.CONTROL),
        hashes=hashes,
        planned=control["planned"],
        events=len(events),
        arrival_delay_ms=200,
        freshness_ms=archive.FRESH_US // 1000,
        units="shares",
        **summary(rows),
        rows=rows,
    )


if __name__ == "__main__":
    OUT.write_text(
        json.dumps(analyse(), indent=2, allow_nan=False) + "\n", encoding="utf8"
    )
