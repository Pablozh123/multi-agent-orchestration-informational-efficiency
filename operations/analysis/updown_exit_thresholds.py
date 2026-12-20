"""Hold-to-settlement control on a fixed grid of ten-share price limits and depth filters."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

from operations.analysis.updown_pairs import depth
from operations.analysis.updown_size_inputs import historical, live
from operations.analysis.updown_sizes import report, trial
from operations.collectors.updown_offset_capture import BASE, publish, slots

OUT = Path("data/results/updown_exit_thresholds_20261220.json")
PROTOCOL = "docs/project/BTC_EXIT_SCHWELLEN_2026-12-20.md"
CUTOVER = int(
    datetime(2026, 12, 20, 20, 5, tzinfo=ZoneInfo("Europe/Zurich")).timestamp()
)
AUGUST = int(datetime(2026, 8, 14, tzinfo=timezone.utc).timestamp())
SIZES = (10, 25, 50, 100)
THRESHOLDS = (0, 100, 250, 400, 450, 500, 550, 600, 750, 1000, 1500, 2000)
GRID = [(n, d) for n in SIZES for d in THRESHOLDS]
SEED = 20261220
MS = 200


def visible(event: dict) -> float:
    signal = event["signal"]
    return depth(signal["offers"], signal["cap"])


def compare(events: list[dict]) -> list[dict]:
    """Preserve fixed price cap. Keep failed and skipped entries in the accounting."""
    selected = {d: [e for e in events if visible(e) >= d] for d in THRESHOLDS}
    rows = []
    for n, d in GRID:
        r = report(selected[d], n, MS)
        rows.append(
            dict(
                size=n,
                threshold=d,
                **{
                    k: r[k]
                    for k in (
                        "signals",
                        "offered",
                        "filled",
                        "missed",
                        "unknown",
                        "cost",
                        "fees",
                        "net",
                        "roi_pct",
                        "adverse",
                        "charged",
                        "without_best_day",
                        "charged_without_best_day",
                    )
                },
            )
        )
    return rows


def quarter_totals(events: list[dict]) -> np.ndarray:
    """One joint row per scheduled UTC quarter. Only the 60s TWAP sample belongs here."""
    cash = np.zeros((8 * 96, len(SIZES), len(THRESHOLDS)))
    for e in events:
        t = e["start"]
        q = (t - AUGUST) // 900
        if not 0 <= q < len(cash) or t % 900 not in (300, 600):
            raise ValueError("outside 60s archive")
        keep = np.searchsorted(THRESHOLDS, visible(e), side="right")
        for i, n in enumerate(SIZES):
            value = trial(e, n, MS).get("net", 0)
            cash[q, i, :keep] += value
    return cash.reshape(len(cash), len(GRID))


def simultaneous(matrix: np.ndarray, draws: int = 9999) -> dict:
    """Centred max statistic with common resampling weights across all variants."""
    n, p = matrix.shape
    if n < 2 or not np.isfinite(matrix).all() or draws < 1:
        raise ValueError("invalid cluster data")
    total = matrix.sum(axis=0)
    centered = matrix - matrix.mean(axis=0)
    scale = np.sqrt((centered**2).sum(axis=0))
    variable = np.ptp(matrix, axis=0) > 0
    intervals = [None] * p
    critical = None
    if variable.any():
        normalized = centered[:, variable] / scale[variable]
        rng = np.random.default_rng(SEED)
        maxima = np.empty(draws)
        for i in range(0, draws, 128):
            weights = rng.multinomial(n, np.full(n, 1 / n), size=min(128, draws - i))
            stat = np.einsum("ij,jk->ik", weights, normalized)
            maxima[i : i + len(weights)] = np.max(np.abs(stat), axis=1)
        critical = float(np.quantile(maxima, 0.95, method="higher"))
        for j in np.flatnonzero(variable):
            radius = critical * scale[j]
            intervals[j] = [
                round(float(total[j] - radius), 6),
                round(float(total[j] + radius), 6),
            ]
    return dict(
        blocks=n,
        draws=draws,
        seed=SEED,
        variants=p,
        estimable=int(variable.sum()),
        critical=critical,
        intervals=intervals,
    )


def archive_study() -> dict:
    groups = {}
    current = []
    for key in ("earlier", "original", "holdout"):
        events, _, meta = historical(key)
        if meta["twap_seconds"] != (30 if key == "holdout" else 60):
            raise ValueError("wrong settlement regime")
        groups[key] = dict(meta=meta, variants=compare(events))
        if key != "holdout":
            current.extend(events)
    variants = compare(current)
    quarters = quarter_totals(current)
    days = quarters.reshape(8, 96, len(GRID)).sum(axis=1)
    if not np.allclose(
        days.sum(axis=0), [r["net"] for r in variants], atol=1e-6, rtol=0
    ):
        raise ValueError("replay and clustered totals disagree")
    uncertainty = {}
    for label, cash in (("quarter", quarters), ("day", days)):
        stats = simultaneous(cash)
        for i, (row, interval) in enumerate(
            zip(variants, stats.pop("intervals"), strict=True)
        ):
            row[label + "_95_adjusted_usd"] = interval
            if label == "day":
                row["daily_net_usd"] = days[:, i].round(6).tolist()
                row["without_best_day"] = round(
                    float(days[:, i].sum() - days[:, i].max()), 6
                )
        uncertainty[label] = stats
    groups["combined_60s"] = dict(
        signals=len(current),
        uncertainty=uncertainty,
        variants=variants,
        first_day="2026-08-14",
        last_day="2026-08-21",
        positive_lower_bounds={
            label: sum(
                bool(
                    r[label + "_95_adjusted_usd"]
                    and r[label + "_95_adjusted_usd"][0] > 0
                )
                for r in variants
            )
            for label in uncertainty
        },
    )
    return dict(protocol=PROTOCOL, arrival_ms=MS, cutover=CUTOVER, **groups)


def live_sections(events: list[dict], meta: dict) -> dict:
    planned = slots()
    due = planned[: meta["due"]]
    if not {e["start"] for e in events}.issubset(due):
        raise ValueError("unexpected live observation")
    sections = {}
    for label, after in (("prior", False), ("prospective", True)):
        sample = [e for e in events if (e["start"] >= CUTOVER) == after]
        sections[label] = dict(
            scheduled=sum((s >= CUTOVER) == after for s in planned),
            due=sum((s >= CUTOVER) == after for s in due),
            starts=sorted(e["start"] for e in sample),
            signals=len(sample),
            variants=compare(sample),
        )
    return dict(
        protocol=PROTOCOL, arrival_ms=MS, cutover=CUTOVER, meta=meta, **sections
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    if parser.parse_args().live:
        publish(BASE / "thresholds.json", live_sections(*live()))
    else:
        publish(OUT, archive_study())
