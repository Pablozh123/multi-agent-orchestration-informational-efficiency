"""Recompute the prospective sample from hash-checked public recordings, offline."""

from collections import Counter, defaultdict
from datetime import datetime
import json
from pathlib import Path
import time

from operations.analysis.updown_btc10_control import observe
from operations.analysis.updown_offset import aggregate
from operations.analysis.updown_pairs import read_block
from operations.analysis.updown_reclock import digest
from operations.analysis.updown_settlement import resolution
from operations.collectors.updown_offset_capture import BASE, publish, slots


def inspect_slot(
    base: Path, start: int, *, tape: dict | None = None
) -> tuple[str, dict | None]:
    if tape:
        raise ValueError("Expected an empty output tape")
    folder = base / str(start)
    book = folder / "btc.json"
    audit = folder / "outcome.json"
    if not book.exists():
        return "missing", None
    manifest = json.loads(book.read_bytes())
    if manifest["start"] != start:
        raise ValueError("Incorrect capture timestamp")
    if abs(manifest["residual_ms"]) > 10:
        return "bad_clock", None
    if not manifest["pm"]["rows"] or manifest["pm"]["capped"]:
        return "incomplete", None
    if not audit.exists():
        return "unsettled", None
    tape = defaultdict(dict) if tape is None else tape
    markets, sources = {}, {}
    read_block(book, "pm", markets, {10: tape}, sources, 0)
    (m,) = manifest["markets"]
    if (
        m["slug"] != f"btc-updown-5m-{start}"
        or m["start"] != start
        or m["end"] != start + 300
        or set(markets) != {m["up"], m["down"]}
        or m["up"] == m["down"]
        or not 0 < m["rate"] < 1
        or "strike_proofs" in sources[book.as_posix()]
    ):
        raise ValueError("Unexpected source or market identity")
    if not any(start * 1000 + 60000 <= t < start * 1000 + 62000 for t in tape):
        return "no_fresh_window", None
    event = observe(tape, markets[m["up"]])
    data = json.loads(audit.read_bytes())
    winner = resolution(data, m["slug"])
    if (
        not winner
        or datetime.fromisoformat(data["endDate"]).timestamp() != m["end"]
        or m["strike"] not in (None, data["priceToBeat"])
    ):
        raise ValueError("Inconsistent resolution")
    event.update(
        settlement={"winner": winner.title(), "hash": digest(audit)},
        manifest=digest(book),
        residual_ms=manifest["residual_ms"],
        rows=manifest["pm"]["rows"],
    )
    return "valid", event


def analyse(base: Path, now: int) -> dict:
    due = [s for s in slots() if now >= s + 80]
    states = Counter()
    issues = {}
    events = []
    for start in due:
        status, event = inspect_slot(base, start)
        states[status] += 1
        if event is None:
            issues[start] = status
        else:
            events.append(event)
    return dict(
        protocol="docs/project/BTC500_2026-12-20.md",
        as_of=now,
        scheduled=len(slots()),
        due=len(due),
        received=len(due) - states["missing"],
        states=states,
        issues=issues,
        events=events,
        statistics=aggregate(events),
    )


if __name__ == "__main__":
    report = analyse(BASE, int(time.time()))
    publish(BASE / "progress.json", report)
    print(
        report["due"],
        report["states"],
        report["statistics"].get("by_delay", {}).get("200ms"),
    )
