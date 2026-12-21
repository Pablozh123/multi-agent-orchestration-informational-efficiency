"""One historical chart. Markers refer to displayed quotes, never own trades."""

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from tape import case, at, to_ms
from detail import load, ROOT


def plot():
    side = case("pop4", 18, [5, 6])[1]
    metrics = load("audit.json")["antalya"]
    checks = load("sensitivity.json")["antalya"][1]["strict"]
    start = to_ms(metrics["anchor"])
    t = np.arange(-20, 151, 0.1)
    q = [at(side, start + round(1000 * x)) for x in t]
    y = [
        100 * float(z["ask"])
        if z and z["ask"] and start + round(1000 * x) - z["ms"] <= 15000
        else np.nan
        for x, z in zip(t, q)
    ]
    fig, ax = plt.subplots(figsize=(10, 4.15), dpi=155)
    fig.subplots_adjust(left=0.078, right=0.965, bottom=0.245, top=0.76)
    fg = "#183143"
    fig.text(
        0.078,
        0.91,
        "Antalya  |  Was kostete ein Anteil auf Noce?",
        size=16,
        color=fg,
        weight="bold",
    )
    fig.text(
        0.078,
        0.835,
        "18. Dezember 2026     ·     Bestes Verkaufsangebot in Cent     ·     Zeiten ab der Bewegung bei Kalshi",
        size=10,
        color=fg,
    )
    ax.set_axisbelow(True)
    ax.grid(axis="y", color="#e3e9ef")
    ax.step(t, y, where="post", color="#224e89", lw=1.7)
    ax.axhline(67, color="#04765d", lw=1.6, ls="--")
    ax.text(
        148,
        67.9,
        "Auszahlung 67 Cent",
        ha="right",
        color="#04765d",
        size=10,
        weight="bold",
    )
    ax.axvline(0, color="#8694a4", lw=1, ls=":")
    for delay in (5, 30, 60, 120):
        entry = checks[str(delay)]
        assert entry and entry["ask_size"] >= 200
        price = entry["ask"] * 100
        ax.scatter(delay + 1, price, s=56, c="#b94a16", zorder=5, edgecolors="white")
        ax.annotate(
            f"{price:.0f} Ct.",
            (delay + 1, price),
            xytext=(0, -18),
            textcoords="offset points",
            ha="center",
            color="#913a10",
            fontsize=9,
            weight="bold",
        )
    ax.spines[:].set_visible(False)
    ax.tick_params(length=0, labelsize=9, labelcolor=fg)
    ax.set_ylim(46, max(72, np.nanmax(y) + 1))
    ax.set_xlim(-20, 150)
    ax.set_xticks(
        [-20, 0, 30, 60, 90, 120, 150],
        ["−20", "07.22.08 Uhr", "+30 s", "+60 s", "+90 s", "+120 s", "+150 s"],
    )
    fig.text(
        0.078,
        0.103,
        "Orange Punkte zeigen 200 sichtbare Anteile nach 5, 30, 60 und 120 Sekunden plus 1 Sekunde Marktverzögerung.",
        fontsize=9,
        color=fg,
    )
    fig.text(
        0.078,
        0.048,
        "Die Uhrzeit der ersten öffentlichen Absage ist unbekannt. Lücken bei mehr als 15 Sekunden ohne Buchänderung.",
        fontsize=9,
        color=fg,
    )
    fig.savefig(ROOT / "Noce.png")


if __name__ == "__main__":
    plot()
