"""Small deterministic summaries and plot of first opportunities, without stacking sizes."""
from __future__ import annotations

from datetime import datetime, timezone
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from operations.analysis.updown_archive import expiry_band
from operations.analysis.updown_impulse import CLOCK_MS, SHARES

ROOT = Path("data/results")


def first_hold(trades: list, outcomes: dict, delay: int) -> dict:
    """Dependence check. Count the first entry only, grouping related payouts."""
    by_end, by_remaining = Counter(), Counter()
    seen = set()
    unknown = 0
    for trade in sorted(trades, key=lambda t: t["entry_ms"]):
        slug = trade["slug"]
        if trade["delay_ms"] != delay or slug in seen:
            continue
        seen.add(slug)
        winner = outcomes[slug]["winner"]
        unknown += winner is None
        amount = SHARES * (winner == trade["side"]) - trade["gross"] - trade["buy_fee"]
        _, _, label, start = slug.split("-")
        end = int(start) + {"5m": 300, "15m": 900}[label]
        remaining = end - (trade["signal_ms"] + CLOCK_MS) / 1000
        by_remaining[expiry_band(remaining)] += amount
        by_end[end] += amount
    return dict(entries=len(seen), unknown=unknown,
                by_expiry={k: round(x, 8) for k, x in by_end.items()},
                by_remaining_upper_s={k: round(x, 8) for k, x in by_remaining.items()},
                without_best_expiry=round(sum(by_end.values())-max(by_end.values(), default=0), 8))


def one_leg(signals: list, folder: Path) -> dict:
    """Actual settlements under two counterfactuals, exactly one venue fills."""
    pm = lm = 0.
    matched = missing = 0
    verified = {}
    for s in signals:
        if s["q"] != 50 or s["kind"] != "cross_equal" or s["results"]["200"][2] != "pair":
            continue
        up_pm = "updown" in s["up"]
        slug = s["down"] if up_pm else s["up"]
        path = folder / (slug + ".audit.json")
        audit = json.loads(path.read_text()) if path.exists() else {}
        if (audit.get("slug") != slug or not audit.get("exact_tokens_and_source")
                or audit.get("pm") not in ("Up", "Down") or audit["pm"] != audit.get("lm")):
            missing += 1
            continue
        verified[slug] = dict(outcome=audit["pm"], trades=audit["total"])
        matched += 1
        pm_won = (audit["pm"] == "Up") == up_pm
        pm += 50 * pm_won - s["rechecks"][int(not up_pm)]["cost"]
        lm += 50 * (not pm_won) - s["rechecks"][int(up_pm)]["cost"]
    return dict(same_outcome=matched, not_verified=missing, verified=verified,
                public_trades=sum(v["trades"] for v in verified.values()),
                only_pm=round(pm, 6), only_limitless=round(lm, 6))


def summarize(signals: list, size: int, delay: int = 200) -> dict:
    subset = [s for s in signals if s["q"] == size and s["kind"] == "cross_equal"]
    states = [s["results"][str(delay)] for s in subset]
    pairs = [net for _, _, outcome, net in states if outcome == "pair"]
    solo = [net for _, _, outcome, net in states if outcome == "single"]
    missing = [s["max_leg_at_limit"] for s, r in zip(subset, states) if r[2] == "unknown"]
    result = dict(signals=len(subset), paired=len(pairs), single=len(solo), unknown=len(missing),
                miss=sum(r[2] == "miss" for r in states), paired_net=round(sum(pairs), 6),
                observed_with_single=round(sum(pairs)+sum(solo), 6),
                unconfirmed_worst=round(sum(pairs)+sum(solo)-sum(missing), 6),
                stress_half_cent=round(sum(pairs)-len(pairs)*size*.01, 6),
                max_exposure=max((s["max_leg_at_limit"] for s in subset), default=None),
                negative_at_limits=sum(s["net_at_limits"] <= 0 for s in subset))
    if delay == 200:
        checks = [s["sequential"] for s in subset]
        sequential = [x["net"] for x in checks if x["net"] is not None]
        unhedged = [x["dex_cost"] for x in checks if x["net"] is None and "dex_cost" in x]
        result.update(sequential_observed=len(sequential), sequential_net=round(sum(sequential), 6),
                      unhedged_count=len(unhedged), unhedged_cost=round(sum(unhedged), 6),
                      sequential_stress=round(sum(sequential)-sum(unhedged), 6))
    return result


def figure(signals: list, path: Path) -> None:
    import matplotlib.pyplot as plt

    rows = sorted((s for s in signals if s["q"] == 50 and s["kind"] == "cross_equal"),
                  key=lambda s: s["t"])
    if not rows:
        return
    height = .76*len(rows)+2.5
    fig, ax = plt.subplots(figsize=(10.8, height))
    labels = []
    for i, s in enumerate(rows):
        dt = datetime.fromtimestamp(s["t"]/1000, timezone.utc)
        slug = s["down"] if "updown" in s["down"] else s["up"]
        side = "Up" if slug == s["down"] else "Down"
        coin, _, interval, _ = slug.split("-")
        labels.append(f"{dt:%H:%M:%S}   {coin.upper()} {interval}   {side}")
        _, _, status, net = s["results"]["200"]
        for dy, amount, color in [(-.17, net, "#126c80"), (.17, s["sequential"]["net"], "#c66325")]:
            if amount is None:
                ax.text(.025, i+dy, "offen", va="center", fontsize=9)
                continue
            ax.barh(i+dy, amount, color=color, height=.28)
            suffix = " (ein Bein)" if dy < 0 and status == "single" else ""
            ax.annotate(f"{amount:+.2f}"+suffix, (amount, i+dy), xytext=(5 if amount >= 0 else -5, 0),
                        textcoords="offset points", ha="left" if amount >= 0 else "right", va="center")
    ax.set_yticks(range(len(rows)), labels)
    ax.set_ylim(len(rows)-.5, -.5)
    ax.axvline(0, color="#435366", linewidth=.8)
    ax.spines[:].set_visible(False)
    ax.tick_params(length=0, pad=7)
    ax.set_axisbelow(True)
    ax.grid(axis="x", alpha=.2)
    ax.margins(x=.22)
    fig.subplots_adjust(left=.30, right=.95, bottom=.9/height, top=1-1.12/height)
    fig.text(.04, 1-.36/height, "Polymarket und Limitless  |  50 Paare", size=17, weight="bold")
    fig.text(.04, 1-.68/height, "Erstes positives Signal je Richtung und Kontraktpaar am 17.12.2026, UTC. Seite auf Limitless.", size=10)
    fig.text(.04, 1-.96/height, "Parallel mit beiden Preislimiten", color="#126c80", weight="bold")
    fig.text(.42, 1-.96/height, "Polymarket nach erneuter Limitless-Abfrage", color="#c66325", weight="bold")
    fig.text(.04, .28/height, "USD nach Taker-Gebühren bei passender Auszahlung. Sichtbare Tiefe, keine bestätigten Fills.", size=10)
    fig.savefig(path, dpi=150)
    plt.close(fig)


def main() -> None:
    pairs = json.loads((ROOT / "updown_pairs.json").read_text())
    raw = (ROOT / "updown_impulse.json").read_bytes()
    impulse = json.loads(raw)
    settlement = json.loads((ROOT / "updown_settlement.json").read_text())
    if sha256(raw).hexdigest() != settlement["source_sha256"]:
        raise ValueError("Settlement needs refresh")
    cut = impulse["rules"]["forward_from_signal_ms"]
    signals = pairs["signals"]
    result = {key: sum(b.get(key, 0) for b in impulse["blocks"])
              for key in ("pm_rows", "cex_rows", "pm_errors", "cex_errors", "capped")}
    result["markets"] = len({m["slug"] for path in pairs["sources"] if "/updown/" in path
                             for m in json.loads(Path(path).read_text())["markets"]})
    result["one_leg"] = one_leg(signals, Path("data/live/updown_limitless"))
    result["first_hold_floor"] = {d: first_hold(impulse["trades"], settlement["snapshots"], int(d))
                                  for d in impulse["total"]}
    strict = [s for k, g in pairs["summary"].items() if k.startswith("cross_equal_")
              for s in g.get("strict_first", [])]
    for window, selection in [("all", signals), ("early", [s for s in signals if s["t"] < cut]),
                              ("late", [s for s in signals if s["t"] >= cut]), ("strict", strict)]:
        result[window] = {size: {d: summarize(selection, size, d)
                                 for d in (100, 150, 200, 350, 500, 1000)} for size in (10, 50, 100)}
    (ROOT / "updown_summary.json").write_text(json.dumps(result, indent=2, allow_nan=False)+"\n")
    figure(signals, ROOT / "updown_pairs.png")


if __name__ == "__main__":
    main()
