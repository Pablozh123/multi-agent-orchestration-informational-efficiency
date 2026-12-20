"""Post-hoc diagnostics, never an entry filter. Keep the same signals at every delay."""

import json
from pathlib import Path

from operations.analysis.updown_btc10_control import DELAYS, summary
from operations.analysis.updown_offset import aggregate
from operations.analysis.updown_offset_prints import CONTROL, OUT as PRINTS
from operations.analysis.updown_reclock import digest

OUT = Path("data/results/updown_offset_comparison_20261220.json")


def paired(events: list[dict]) -> dict:
    common = [
        e
        for e in events
        if "t" in e["decision"]
        and all(e["trials"][k]["status"] in {"observed", "miss"} for k in DELAYS)
    ]
    results = {}
    if common:
        for key in DELAYS:
            z = summary(common, key)
            results[key] = dict(
                observed=z["statuses"]["observed"], net_usd=z["net_usd"]
            )
    return dict(decisions=len(common), by_delay=results)


def compare(history: dict, purchases: dict) -> dict:
    events = history["events"]
    evidence = {p["start"] for p in purchases["rows"] if p["reported"]}
    confirmed = aggregate([e for e in events if e["start"] in evidence])
    if (
        confirmed["markets"] != purchases["reported"]
        or len(events) != purchases["events"]
    ):
        raise ValueError("Unmatched print evidence")
    return dict(
        paired=paired(events),
        with_public_buy=dict(
            markets=confirmed["markets"],
            net_usd=confirmed["by_delay"]["200ms"]["net_usd"],
            visible_without_best_day_usd=confirmed["visible_without_best_day_usd"],
        ),
    )


def chart(daily: dict, matched: dict, path: Path) -> None:
    from matplotlib.figure import Figure

    fig = Figure(figsize=(10.5, 4.65), dpi=145, facecolor="#f6f8fa")
    left, right = fig.subplots(1, 2)
    fig.subplots_adjust(left=0.075, right=0.97, top=0.72, bottom=0.21, wspace=0.21)
    fig.text(
        0.05,
        0.89,
        "BTC 5m   /   Zehn Anteile auf der günstigeren Seite",
        fontsize=17,
        weight="bold",
        color="#12344b",
    )
    fig.text(
        0.05,
        0.815,
        "Polymarket   ·   18. bis 21. August 2026 UTC   ·   Modelliertes Netto in USD nach Gebühren",
        fontsize=10.5,
        color="#405569",
    )
    delays = sorted(
        (k for k in matched["by_delay"] if k.endswith("ms")), key=lambda k: DELAYS[k][0]
    )
    for axis, title, labels, values in [
        (
            left,
            "Tagesergebnis bei 200 ms",
            [d[-2:] + ".08." for d in daily],
            [v["net_usd"] for v in daily.values()],
        ),
        (
            right,
            f"Dieselben {matched['decisions']} Signale je Verzögerung",
            [k.replace("ms", " ms") for k in delays],
            [matched["by_delay"][k]["net_usd"] for k in delays],
        ),
    ]:
        axis.set_facecolor("none")
        axis.set_title(
            title, loc="left", color="#12344b", weight="bold", fontsize=11, pad=10
        )
        axis.set_ylim(-40, 80)
        axis.spines[:].set_visible(False)
        axis.tick_params(length=0, colors="#405569", labelsize=9)
        axis.set_axisbelow(True)
        axis.grid(axis="y", color="#dae2e8", lw=0.8)
        axis.axhline(0, color="#566b7c", lw=1)
        bars = axis.bar(
            labels,
            values,
            width=0.61,
            color=["#007c78" if v > 0 else "#b4472b" for v in values],
        )
        axis.bar_label(bars, fmt="%+.2f", padding=3, color="#12344b", fontsize=9)
    fig.text(
        0.05,
        0.065,
        "Links zählen nur sichtbare Käufe. Rechts bleiben auch verfehlte Limits mit null im Vergleich. Keine echten Orders.",
        color="#405569",
        fontsize=9,
    )
    fig.savefig(path)


if __name__ == "__main__":
    source = json.loads(CONTROL.read_bytes())
    prints = json.loads(PRINTS.read_bytes())
    if prints["control_sha256"] != digest(CONTROL):
        raise ValueError("Recompute print comparison for this replay")
    result = compare(source, prints["purchases"])
    chart(
        source["scenarios"]["current"]["by_day"],
        result["paired"],
        OUT.with_suffix(".png"),
    )
    OUT.write_text(
        json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf8"
    )
