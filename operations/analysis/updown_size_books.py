"""Build bounded, outcome-blind slices around the frozen ten-share decision."""

from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path

from operations.analysis.updown_cex_hedge import control_case
from operations.analysis.updown_offset_book import archive_frames, priced
from operations.analysis.updown_offset_replay import windows
from operations.analysis.updown_pairs import delayed, snapshots
from operations.analysis.updown_reclock import digest
from operations.collectors import updown_offset_history
from operations.collectors.updown_offset_contracts import STARTS

CACHE = Path("data/live/btc_size_books")
WAITS = (100, 110, 125, 150, 155, 160, 175, 200, 250, 350, 500, 1000)
RULE = dict(venue="pm", minimum=5, rate=0.05, up="up", down="down")


def extract(grid: dict, s: int) -> dict:
    m = dict(RULE, start=s, slug=f"btc-updown-5m-{s}")
    tape = priced(grid, m)
    item = dict(start=s, status="gap")
    for name, step in (("signal", 50), ("fast", 5)):
        d = control_case(tape, m, step_ms=step)
        if "t" not in d:
            item[name] = None
            continue
        t, side = d["t"], d["side"]
        offers = tape[t][side][5]
        arrivals = {}
        for wait in WAITS:
            _, q = delayed(tape, t, side, wait)
            arrivals[str(wait)] = q[5] if q is not None else None
        item[name] = dict(
            t=t, side=side, cap=d["pm_limit"], offers=offers, arrivals=arrivals
        )
    if any(t % 50 == 0 and 60000 <= t - s * 1000 < 62000 for t in tape):
        item["status"] = "decision" if item["signal"] else "no_pair"
    return item


def build_day(root: Path, day: int, starts: tuple, files: dict) -> None:
    name = f"l2/date=2026-08-{day:02d}/part-0.parquet"
    path = root / name
    if digest(path) != files[name][1]:
        raise ValueError("Archive hash mismatch")
    schedule = [s for s in starts if datetime.fromtimestamp(s, timezone.utc).day == day]
    items, counts = {}, Counter()
    for s, rows in windows(path, schedule):
        if s not in schedule or s in items:
            raise ValueError("Duplicate or unexpected market")
        ticks = snapshots(archive_frames(rows, counts), counts, offset=0, step_ms=5)
        grid = {t: q for t, q in ticks if 60000 <= t - s * 1000 < 63000 and q}
        items[s] = extract(grid, s)
    if len(items) != 192 or len(schedule) != 192:
        raise ValueError("Missing scheduled starts")
    report = dict(source=files[name][1], items=list(items.values()), diagnostics=counts)
    CACHE.mkdir(exist_ok=True, parents=True)
    out = CACHE / f"{day}.json"
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(report, allow_nan=False) + "\n", encoding="utf8")
    tmp.replace(out)
    print(day, Counter(e["status"] for e in items.values()), flush=True)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--earlier", action="store_true")
    group.add_argument("--holdout", action="store_true")
    args = parser.parse_args()
    if args.holdout:
        from operations.collectors import updown_depth_history as archive

        starts = archive.STARTS
    elif args.earlier:
        from operations.collectors import updown_size_history as archive

        starts = archive.STARTS
    else:
        archive = updown_offset_history
        starts = STARTS
    for day in archive.DAYS:
        build_day(archive.ROOT, day, starts, archive.FILES)
