"""Plot raw binary mask samples and the validation-only fourth observation."""

import matplotlib

matplotlib.use("Agg")
from datetime import date

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from archive import ROOT
from clouds import load
from matplotlib.colors import ListedColormap
from matplotlib.patches import Rectangle


def figure() -> None:
    t = pd.read_csv(ROOT / "results.csv")
    r = t.loc[t.gain.idxmax()]
    print("example", r.day, r.s, r.gain, r.url)
    images = list(np.load(ROOT / "masks.npz")[f"{r.day}_{r.s}"])
    images.append(load(date.fromisoformat(r.day), 51)[1][r.s])
    scans = pd.read_csv(ROOT / "scans.csv")
    times = scans[scans.day == r.day]
    start = pd.to_datetime(times.start, format="mixed").dt.tz_convert(
        "America/Los_Angeles"
    )
    cover = [r.initial, r.mid, r.here, r.observed]
    fig = plt.figure(figsize=(15, 6.3), facecolor="#f5f6f4")
    ink = "#0b2b3f"
    accent = "#ae421a"
    fig.text(
        0.035,
        0.93,
        "Die Wolkenkante erreicht Seattle",
        fontsize=23,
        fontweight="bold",
        color=ink,
    )
    fig.text(
        0.035,
        0.865,
        "KSEA   /   2. Dezember 2026   /   Ortszeit   /   Norden oben   /   Je 100 × 100 km",
        fontsize=13,
        color="#396074",
    )
    for i, (pic, stamp, c) in enumerate(zip(images, start, cover)):
        left = 0.035 + 0.231 * i + 0.022 * (i == 3)
        ax = fig.add_axes([left, 0.235, 0.217, 0.517])
        ax.imshow(
            pic,
            extent=(-76.25, 76.25, -76.25, 76.25),
            origin="upper",
            cmap=ListedColormap(["#15486a", "#d6e5eb"]),
            vmin=0,
            vmax=1,
            interpolation="nearest",
        )
        ax.set(xlim=(-50, 50), ylim=(-50, 50), xticks=[], yticks=[])
        for sp in ax.spines.values():
            sp.set_color("#6e8696")
        ax.set_title(
            stamp.strftime("%H.%M") + " Uhr",
            fontsize=15,
            loc="left",
            color=ink,
            fontweight="bold",
            pad=9,
        )
        ax.set_title(
            "Kontrolle" if i == 3 else "Vor Entscheid",
            fontsize=11,
            loc="right",
            color=accent if i == 3 else "#396074",
            pad=9,
        )
        ax.add_patch(
            Rectangle(
                (-6.25, -6.25),
                12.5,
                12.5,
                linewidth=1.4,
                edgecolor="#ff812e",
                facecolor="none",
            )
        )
        ax.scatter(0, 0, c="#ff812e", edgecolors="#562506", s=38, zorder=10)
        if i == 2:
            x, y = -10 * r.east_cells, -10 * r.north_cells
            ax.annotate(
                "",
                xy=(0, 0),
                xytext=(x, y),
                arrowprops=dict(
                    arrowstyle="-|>", lw=3.3, color="#ff812e", mutation_scale=20
                ),
            )
            ax.add_patch(
                Rectangle(
                    (x - 6.25, y - 6.25),
                    12.5,
                    12.5,
                    linewidth=1.4,
                    linestyle="--",
                    edgecolor="#bf4a0c",
                    facecolor="none",
                )
            )
        if i == 0:
            ax.plot([-43, -23], [-42, -42], color=ink, lw=2.4)
            ax.text(
                -33,
                -39,
                "20 km",
                ha="center",
                fontsize=9,
                color=ink,
                bbox=dict(facecolor="white", edgecolor="none", pad=1),
            )
        fig.text(
            left, 0.182, f"{c:.0%} bewölkt", color=ink, fontsize=14, fontweight="bold"
        )
    fig.text(
        0.035,
        0.105,
        "Dunkelblau = klar    •    Hellblau = bewölkt    •    Orange = Messort und Umgebung    •    Pfeil = geschätzte Verlagerung in 40 Minuten",
        color=ink,
        fontsize=12,
    )
    fig.text(
        0.035,
        0.045,
        "NOAA GOES-18, binäre Wolkenmaske. Scanbeginn angegeben. Entscheid um 11.25 Uhr. Das letzte Bild dient ausschliesslich zur Kontrolle.",
        color="#396074",
        fontsize=11,
    )
    fig.savefig(ROOT / "seattle.png", dpi=165)
    plt.close(fig)


def costs() -> None:
    orders = pd.read_csv(ROOT / "orders.csv", dtype={"anchor": str})
    data = (
        orders.query("anchor=='0' and model=='p_move'")
        .sort_values(["day", "s"])
        .reset_index(drop=True)
    )
    baseline = set(orders.query("anchor=='0' and model=='p_single'").condition)
    ink, grey, good, bad = "#0b2b3f", "#537080", "#04796d", "#bb461f"
    fig = plt.figure(figsize=(12.7, 6.3), facecolor="#f5f6f4")
    fig.text(
        0.04,
        0.915,
        "Wie viel vom Modellvorteil blieb am Ask?",
        color=ink,
        fontsize=21,
        fontweight="bold",
    )
    fig.text(
        0.04,
        0.848,
        "Acht Signale um 11.25 Uhr   /   Zehn Stück je Signal   /   In Cent pro Anteil",
        fontsize=12,
        color=grey,
    )
    ax = fig.add_axes([0.34, 0.19, 0.584, 0.575], facecolor="none")
    ax.set_xlim(-11, 17)
    ax.set_ylim(len(data) - 0.42, -0.58)
    ax.axvline(0, color=ink, lw=1.1)
    ax.axvline(5, color=grey, ls=":", lw=1.2)
    ax.grid(axis="x", color="#ccd9df", lw=0.6, zorder=0)
    ax.set_xticks([-10, -5, 0, 5, 10, 15])
    ax.set_yticks([])
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.tick_params(length=0, colors=grey, labelsize=10)
    for i, r in data.iterrows():
        extra = r.condition not in baseline
        ref = 100 * (r.fair - (r.price if r.side == "YES" else 1 - r.price))
        net = -100 * r.gap_price
        color = good if net > 0 else bad
        if extra:
            ax.axhspan(i - 0.45, i + 0.45, facecolor="#f7dfc2", zorder=-1)
        ax.plot([net, ref], [i, i], lw=2.8, color="#9cafba", zorder=2)
        ax.scatter(ref, i, s=70, edgecolor=ink, facecolor="white", lw=1.6, zorder=3)
        ax.scatter(net, i, s=82, color=color, zorder=4)
        ax.text(
            net - 0.58,
            i,
            f"{net:+.2f}",
            color=color,
            va="center",
            ha="right",
            fontsize=11,
            fontweight="bold",
        )
        dt = pd.Timestamp(r.day)
        city = "Seattle" if r.s == "SEA" else "San Francisco"
        ax.text(
            -25.4,
            i,
            f"{dt:%d.%m.}   {city}   {r.side}" + (" *" if extra else ""),
            clip_on=False,
            color=ink,
            fontsize=12,
            va="center",
            fontweight="bold" if extra else "normal",
        )
    fig.text(
        0.04,
        0.095,
        "○   Vorteil gegenüber der Preisreihe      ●   Vorteil nach Buchpreis und Gebühr      |      Positive Werte liegen unter dem Modellwert.",
        fontsize=11,
        color=ink,
    )
    fig.text(
        0.04,
        0.04,
        "* Einziges zusätzliches Signal gegenüber dem Einzelbild. Die Differenzen sind Schätzungen vor der Abrechnung.",
        fontsize=10.5,
        color=grey,
    )
    fig.savefig(ROOT / "kosten.png", dpi=130)
    plt.close(fig)


if __name__ == "__main__":
    figure()
    costs()
