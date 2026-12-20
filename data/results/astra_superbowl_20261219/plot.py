"""Two windows in UTC, only YES taker buys, no interpolation."""

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter
from analyse import tape, anchors
from datetime import datetime, UTC
from study import sec


def main() -> None:
    fig, (a, b) = plt.subplots(2, 1, figsize=(10, 6.6))
    fig.subplots_adjust(left=0.09, right=0.96, bottom=0.14, top=0.82, hspace=0.57)
    ink = "#162f45"
    fig.text(
        0.065, 0.935, "Apple beim Super Bowl LX", size=20, color=ink, weight="bold"
    )
    fig.text(
        0.065,
        0.884,
        "Gemeldete YES-Käufe in Cent. Jeder Punkt steht für einen Abschluss, unabhängig von der Stückzahl.",
        size=10,
        color=ink,
    )
    for ax, x, y, title, markers, fmt in [
        (
            a,
            "02-06T08:00",
            "02-09T03:40",
            "Der Hinweis stand bereits am Freitag im Text.",
            [("THR", "The Hollywood Reporter"), ("Cadillac", "Video")],
            "%d.%m. %Hh",
        ),
        (
            b,
            "02-09T02:26",
            "02-09T02:55",
            "Selbst nach dem grossen Kauf fiel der Preis wieder zurück.",
            [("Cadillac", "Cadillac auf YouTube")],
            "%H:%M",
        ),
    ]:
        t0, t1 = sec(x), sec(y)
        pairs = [(s, 100 * p) for s, p, q in tape("Apple") if t0 <= s <= t1]
        ax.scatter(
            *zip(*pairs),
            s=22 if ax is b else 12,
            color="#087a7c",
            alpha=0.76,
            linewidth=0,
            zorder=3,
        )
        ax.set_xlim(t0, t1)
        ax.set_ylim((75, 105) if ax is b else (0, 108))
        ax.set_yticks(range(75, 101, 5) if ax is b else range(0, 101, 25))
        ax.set_xticks(
            range(sec("02-09T02:30"), t1, 300)
            if ax is b
            else range(sec("02-06T12:00"), t1, 43200)
        )
        ax.xaxis.set_major_formatter(
            FuncFormatter(
                lambda t, _, f=fmt: datetime.fromtimestamp(t, UTC).strftime(f)
            )
        )
        ax.grid(axis="y", color="#e2e7ea")
        ax.tick_params(length=0, pad=6, labelsize=9, colors=ink)
        ax.spines[:].set_visible(False)
        ax.set_title(title, loc="left", fontsize=12, weight="bold", color=ink, pad=9)
        for name, label in markers:
            ts = anchors[name][1]
            ax.axvline(ts, color="#bc5718", lw=1.25, linestyle="--")
            right = ts > t0 + (t1 - t0) * 0.65
            ax.annotate(
                label,
                (ts, 0.94 if not right else 0.28),
                xycoords=("data", "axes fraction"),
                xytext=(-6 if right else 6, 0),
                textcoords="offset points",
                ha="right" if right else "left",
                va="top",
                fontsize=9,
                color="#a2420d",
                bbox=dict(edgecolor="none", facecolor="white", alpha=0.88, pad=1),
            )
    fig.text(
        0.065,
        0.028,
        "UTC, Februar 2026. Quellenzeiten sind keine eigenen Empfangszeiten. Historische Verkaufsangebote fehlen.",
        size=9,
        color=ink,
    )
    fig.savefig("comparison.png", dpi=150)


if __name__ == "__main__":
    main()
