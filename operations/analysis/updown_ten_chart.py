"""Plot directly from the verified BTC 10-share result."""

import json
from pathlib import Path

from operations.analysis.updown_ten import START


def buckets(row: dict) -> tuple[float, float, float]:
    total, full, missing = row["starts"], row["full"], row["unknown"]
    small = total - full - missing
    if min(full, small, missing) < 0 or not total:
        raise ValueError("Inconsistent visible liquidity")
    return 100 * full / total, 100 * small / total, 100 * missing / total


def cumulative(cases: list[dict]) -> tuple[list, list]:
    x, y = [0], [0]
    for c in sorted(cases, key=lambda w: w["t"]):
        if c["ordered_strikes"]:
            x.append((c["t"] - START * 1000) / 60000)
            y.append(round(y[-1] + c["adverse_usd"], 6))
    return x + [240], y + [y[-1]]


def draw(report: dict, path: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    navy, teal, amber, grey = "#15304D", "#087B72", "#D88138", "#CFD9E5"
    fig, (a, b) = plt.subplots(2, 1, figsize=(10, 7))
    fig.subplots_adjust(left=0.19, right=0.93, top=0.80, bottom=0.185, hspace=0.85)
    fig.text(
        0.04,
        0.93,
        "BTC Up/Down   |   Was bleibt von zehn Stück?",
        weight="bold",
        color=navy,
        size=19,
    )
    fig.text(
        0.04,
        0.86,
        "Sichtbare Menge am Preislimit nach der jeweiligen Verzögerung",
        weight="bold",
        color=navy,
        size=13,
    )
    labels = ["Limitless 5m", "Limitless 15m", "Polymarket 5m", "Polymarket 15m"]
    keys = ["limitless_5m", "limitless_15m", "pm_5m", "pm_15m"]
    for i, k in enumerate(keys):
        vals = buckets(report["depth"][f"{k}_10"])
        left = 0
        for v, col, name in zip(
            vals, (teal, amber, grey), ("10 Stück", "Weniger als 10", "Unbekannt")
        ):
            a.barh(
                i, v, left=left, color=col, height=0.65, label=name if not i else None
            )
            left += v
        a.text(1.5, i, f"{vals[0]:.1f} %", va="center", weight="bold", color="white")
    a.set(yticks=range(4), yticklabels=labels, xlim=(0, 100), xticks=[])
    a.invert_yaxis()
    a.legend(frameon=False, ncol=3, loc="upper left", bbox_to_anchor=(-0.02, 0.0))
    fig.text(
        0.04,
        0.46,
        "Polymarket zuerst, passende Schwellen   |   Kumuliertes Stressszenario in USD",
        color=navy,
        weight="bold",
        size=12,
    )
    x, y = cumulative(report["cases"])
    b.axhline(0, color=grey)
    b.axvline(120, color=grey, ls="--")
    b.step(x, y, where="post", lw=2.5, color=navy)
    b.scatter(240, y[-1], s=36, color=navy, clip_on=False)
    b.annotate(
        f"{y[-1]:+.2f}",
        (240, y[-1]),
        xytext=(6, 0),
        textcoords="offset points",
        va="center",
        weight="bold",
        color=navy,
    )
    b.set(
        xlim=(0, 240),
        xticks=[0, 60, 120, 180, 240],
        xticklabels=["21:45", "22:45", "23:45", "00:45", "01:45 UTC"],
    )
    b.margins(y=0.2)
    for ax in (a, b):
        ax.spines[:].set_visible(False)
        ax.tick_params(length=0, pad=7, colors=navy)
    fig.text(
        0.04,
        0.065,
        "Oben zählen wiederholte Buchbeobachtungen. Unten zählt höchstens ein Signal pro Markt.",
        color=navy,
    )
    fig.text(
        0.04,
        0.03,
        "Unbestätigte Käufe belasten den ersten Einsatz. Sichtbare Gegenkäufe sind simuliert. Keine eigenen Orders.",
        color=navy,
    )
    fig.savefig(path, dpi=160)
    plt.close(fig)


if __name__ == "__main__":
    source = Path("data/results/updown_ten_20261219.json")
    draw(json.loads(source.read_bytes()), source.with_suffix(".png"))
