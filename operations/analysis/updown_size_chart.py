"""Plot modelled liquidity from the two archived windows under the 60s rule."""

import json
from matplotlib.figure import Figure

from operations.analysis.updown_sizes import OUT


def render(study: dict) -> Figure:
    sizes = (10, 25, 50, 100, 200, 250, 500, 1000)
    labels = ["1’000" if n == 1000 else str(n) for n in sizes]
    groups = [study[k]["results"] for k in ("earlier", "original")]
    count = sum(g["signals"] for g in groups)

    def percent(n: int, metric: str) -> float:
        cases = sum(g["sizes"][str(n)]["fixed"]["200"][metric] for g in groups)
        return cases * 100 / count

    fig = Figure(figsize=(9.8, 4.7), dpi=145, facecolor="#f7f9fb")
    ax = fig.subplots()
    fig.subplots_adjust(left=0.075, right=0.98, top=0.76, bottom=0.23)
    fig.text(
        0.048,
        0.90,
        "BTC 5m   /   Wie viel bleibt zum ursprünglichen Limit sichtbar?",
        weight="bold",
        color="#142d42",
        fontsize=15,
    )
    fig.text(
        0.048,
        0.824,
        f"14. bis 21. August 2026 UTC   ·   {count:,} Signale   ·   Polymarket   ·   60 Sekunden TWAP".replace(
            ",", "’"
        ),
        fontsize=10.5,
        color="#41596d",
    )
    ax.set_facecolor("none")
    ax.bar(
        labels,
        [percent(n, "offered") for n in sizes],
        color="#bdcdd9",
        width=0.65,
        label="Beim Entscheid ausreichend",
    )
    bars = ax.bar(
        labels,
        [percent(n, "filled") for n in sizes],
        color="#006f69",
        width=0.65,
        label="Beim Entscheid und 200 ms später ausreichend",
    )
    for bar in bars:
        h = bar.get_height()
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            h - 5 if h >= 10 else h + 5,
            f"{h:.1f} %",
            va="center",
            ha="center",
            color="white" if h >= 10 else "#142d42",
            fontsize=9,
            weight="bold",
        )
    ax.set_ylim(0, 103)
    ax.set_yticks([0, 25, 50, 75, 100], labels=["0 %", "25 %", "50 %", "75 %", "100 %"])
    ax.spines[:].set_visible(False)
    ax.set_axisbelow(True)
    ax.tick_params(colors="#324b60", length=0, pad=6)
    ax.grid(axis="y", color="#dce4ea")
    ax.legend(loc="upper right", frameon=False, fontsize=9)
    fig.text(
        0.05,
        0.103,
        "Anzahl Anteile je Kauf",
        fontsize=10,
        color="#142d42",
        weight="bold",
    )
    fig.text(
        0.05,
        0.042,
        "Anteil aller Signale. Fehlende Kurse zählen nicht als sichtbar. Eigene Ausführungen wurden nicht gemessen.",
        fontsize=9,
        color="#41596d",
    )
    return fig


if __name__ == "__main__":
    render(json.loads(OUT.read_bytes())).savefig(OUT.with_suffix(".png"))
