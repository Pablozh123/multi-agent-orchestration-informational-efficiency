"""Reproduce the predeclared BTC exit grid from local, hash-checked inputs."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

import numpy as np

from operations.analysis.updown_exit import methods, simulate, summarize
from operations.analysis.updown_exit_books import (
    CACHE,
    SECONDS,
    control,
    earlier,
    recent,
)
from operations.analysis.updown_exit_thresholds import (
    CUTOVER,
    SIZES,
    THRESHOLDS,
    simultaneous,
    visible,
)
from operations.analysis.updown_reclock import digest
from operations.analysis.updown_size_inputs import historical, live
from operations.analysis.updown_sizes import trial
from operations.collectors.updown_offset_capture import publish
from operations.collectors import updown_exit_capture as capture

OUT = Path("data/results/updown_exit_20261220.json")


def attach(events: list[dict], source) -> dict:
    raw = {}
    hashes = {}
    for day in source.DAYS:
        path = CACHE / f"{day}.json"
        cache = json.loads(path.read_bytes())
        sha = source.FILES[f"l2/date=2026-08-{day:02d}/part-0.parquet"][1]
        if (
            cache["day"] != day
            or cache["source_sha256"] != sha
            or len(cache["items"]) != 192
        ):
            raise ValueError("Invalid exit-book source")
        hashes[str(day)] = digest(path)
        for start, checkpoints in cache["items"].items():
            s = int(start)
            if (
                s in raw
                or datetime.fromtimestamp(s, timezone.utc).day != day
                or s % 900 not in (300, 600)
            ):
                raise ValueError("Unexpected exit observation")
            raw[s] = {
                int(k): {int(ms): q for ms, q in window.items()}
                for k, window in checkpoints.items()
            }
    for e in events:
        e["books"] = raw[e["start"]]
    return hashes


def coverage(events: list[dict], seconds: tuple) -> dict:
    result = {}
    for sec in seconds:
        windows = [e["books"].get(sec, {}) for e in events]
        result[str(sec)] = dict(
            signals=len(events),
            decision=sum(bool(w.get(0)) for w in windows),
            both=sum(bool(w.get(0) and w.get(200)) for w in windows),
        )
    return result


def annotate(results: dict, days: list[str]) -> None:
    """Simultaneous uncertainty across all sizes, depths and policies using UTC days."""
    if len(days) < 2:
        return
    matrix = []
    baseline = []
    for key, r in results.items():
        if set(r["days"]) - set(days):
            raise ValueError("Unrecognised date")
        base = results[key.rsplit("/", 1)[0] + "/hold"]
        matrix.append([r["days"].get(d, 0.0) for d in days])
        baseline.append([base["days"].get(d, 0.0) for d in days])
    totals = np.asarray(matrix).T
    delta = totals - np.asarray(baseline).T
    for field, values in (("net95", totals), ("delta95", delta)):
        bands = simultaneous(values)["intervals"]
        for r, band in zip(results.values(), bands, strict=True):
            r[field] = band


def evaluate(
    events: list[dict],
    seconds: tuple,
    ms: int = 200,
    half: bool = False,
    thresholds=THRESHOLDS,
) -> dict:
    results = {}
    depths = [visible(e) for e in events]
    for n in SIZES:
        entries = [trial(e, n, ms, half=half) for e in events]
        for policy in methods(seconds):
            rows = [
                simulate(e, n, policy, ms, half, x)
                for e, x in zip(events, entries, strict=True)
            ]
            for minimum in thresholds:
                selected = [
                    r for d, r in zip(depths, rows, strict=True) if d >= minimum
                ]
                results[f"{n}/{minimum}/{policy}"] = summarize(selected)
    return results


def study(events: list[dict], seconds: tuple, days: list[str] | None = None) -> dict:
    main = evaluate(events, seconds)
    if days:
        annotate(main, days)
    stress = {
        label: evaluate(events, seconds, ms, half, (500,))
        for label, ms, half in (
            ("350ms", 350, False),
            ("500ms", 500, False),
            ("half", 200, True),
        )
    }
    trace = [simulate(e, 10, "sell90") for e in events if visible(e) >= 500]
    return dict(
        coverage=coverage(events, seconds),
        primary=main["10/500/sell90"],
        cases=trace,
        main=main,
        stress=stress,
    )


def archive() -> dict:
    groups = {}
    combined = []
    for key, source in (
        ("earlier", earlier),
        ("original", recent),
        ("holdout", control),
    ):
        events, _, meta = historical(key)
        meta["exit_cache"] = attach(events, source)
        if key == "holdout":
            groups["control30"] = dict(meta=meta, **study(events, SECONDS))
        else:
            combined.extend(events)
            groups[key] = dict(
                meta=meta,
                coverage=coverage(events, SECONDS),
                at500=evaluate(events, SECONDS, thresholds=(500,)),
            )
    groups["search60"] = study(
        combined, SECONDS, [f"2026-08-{day}" for day in range(14, 22)]
    )
    return groups


def prospective() -> dict:
    all_events, meta = live()
    events = [e for e in all_events if e["start"] >= CUTOVER]
    for e in events:
        e["books"] = {
            sec: capture.read_exit(capture.BASE, e["start"], sec)
            for sec in capture.SECONDS
        }
    return dict(
        cutover=CUTOVER,
        scheduled=len(capture.STARTS),
        meta_including_prior=meta,
        due=sum(s + 80 <= meta["as_of"] for s in capture.STARTS),
        signals=len(events),
        **study(events, capture.SECONDS),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    if parser.parse_args().live:
        output = capture.BASE / "progress.json"
        result = dict(forward=prospective())
    else:
        output = OUT
        result = archive()
    publish(output, dict(protocol="docs/project/BTC_EXIT_2026-12-20.md", **result))
    for key, value in result.items():
        if "primary" in value:
            print(key, value["primary"])
