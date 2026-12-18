"""Offline December BTC evidence. Preserve different clocks, denominators and sizes."""

from collections import Counter
from hashlib import sha256
import json
from math import isclose
from pathlib import Path
from statistics import median

from operations.analysis.updown_confirmed import HOLDOUT, NETWORK, ordered_strikes
from operations.analysis.updown_pairs import eligible_blocks

ROOT = Path(__file__).resolve().parents[2]
RUN = ROOT / "data/live/btc_depth_20261218"


def read(path: Path) -> dict:
    return json.loads(path.read_bytes())


def intervals(info: dict, length: int) -> list[dict]:
    """Single taker events per equal exposure. Repeated events within one market count."""
    low = 0
    result = []
    for high in (30, 60, 120, 300, 900):
        if high > length:
            break
        count = info["by_remaining_s"][str(high)]["trades_ge"]["10"]
        minutes = (high - low) * info["complete"] / 60
        result.append(
            dict(
                lower_exclusive=low,
                upper_inclusive=high,
                events_ge10=count,
                market_minutes=minutes,
                per_100_market_minutes=round(count * 100 / minutes, 4),
            )
        )
        low = high
    return result


def timed_activity(history: dict, week: dict) -> list[dict]:
    segment = history[f"{week['minutes']}m"]
    n = segment["complete"] + week["complete_markets"]
    counts = {}
    for limit, within in segment["by_remaining_s"].items():
        if not limit.isdecimal() or int(limit) > week["minutes"] * 60:
            continue
        older = week["by_remaining_s"][limit]["trades_ge"]
        counts[limit] = dict(
            trades_ge={
                q: within["trades_ge"][q] + older[q] for q in ("10", "50", "100")
            }
        )
    bands = intervals(dict(complete=n, by_remaining_s=counts), week["minutes"] * 60)
    for band in bands:
        amounts = counts[str(band["upper_inclusive"])]["trades_ge"]
        band.update(events_ge50=amounts["50"], events_ge100=amounts["100"])
    return bands


def verify_pair(a: dict) -> None:
    if (
        not a["exact_tokens_and_source"]
        or a["pm"] not in ("Up", "Down")
        or a["pm"] != a["lm"]
        or not isclose(float(a["pm_strike"]), float(a["lm_strike"]), rel_tol=1e-12)
    ):
        raise ValueError("Manual review required for settlement disagreement")


def confirmed_risk(rows: list[dict]) -> dict:
    known = [r["net"] for r in rows if r["net"] is not None]
    missing = [r["max_leg_at_limit"] for r in rows if r["status"] == "unknown"]
    return dict(
        signals=len(rows),
        statuses=Counter(r["status"] for r in rows),
        observed_usd=round(sum(known), 6) if known else None,
        stress_usd=round(sum(known) - sum(missing), 6) if known or missing else None,
    )


def credit(rows: list[dict]) -> dict:
    return dict(
        count=len(rows),
        statuses=Counter(r["status"] for r in rows),
        adverse_usd=round(sum(r["adverse_usd"] for r in rows), 6) if rows else None,
        if_hedge_fails_usd=round(sum(r["no_hedge_usd"] for r in rows), 6)
        if rows
        else None,
    )


def execution_risk(cases: list[dict]) -> dict:
    """Hold signal selection fixed. A missed hedge can lose the full PM outlay."""
    delays = {}
    for ms in NETWORK:
        results = [r["network_ms"][str(ms)] for r in cases]
        delays[ms] = dict(
            statuses=Counter(status for status, _ in results),
            stress_usd=round(sum(v for _, v in results), 6) if results else None,
        )
    limits = None
    if cases and all(r["status"] == "pair" for r in cases):
        gross = sum(r["full_at_limits_usd"] for r in cases)
        cost = sum(r["pm_at_limit_usd"] for r in cases)
        limits = dict(
            full_usd=round(gross, 6),
            all_hedges_lost_usd=round(-cost, 6),
            hedge_break_even_pct=round(100 * cost / (cost + gross), 4),
            one_failure_worst_usd=round(
                gross
                - max(r["pm_at_limit_usd"] + r["full_at_limits_usd"] for r in cases),
                6,
            ),
        )
    return dict(limits=limits, network_ms=delays)


def combine(history: dict, week: dict) -> dict:
    """Count contracts, not trade size, across two adjacent completed windows."""
    if (
        not week["complete"]
        or week["end_s"] != history["start_s"]
        or week["complete_markets"] != week["scheduled"]
    ):
        raise ValueError("Unverified or overlapping history")
    segment = history[f"{week['minutes']}m"]
    n = segment["complete"] + week["complete_markets"]
    a, b = segment["window"], week["activity"]
    hits = {s: a["markets_ge"][s] + b["markets_ge"][s] for s in ("10", "50", "100")}
    return dict(
        contracts=n,
        active=a["markets"] + b["markets"],
        events=a["trades"] + b["trades"],
        markets_ge=hits,
        pct_ge={s: round(100 * k / n, 4) for s, k in hits.items()},
    )


def nearby(events: list, signal: int) -> dict:
    """Reported same-side BUYs at the limit or better. Never treated as our fills."""
    out = {}
    for side in ("before", "after"):
        window = [
            (t, received, q)
            for t, received, q in events
            if abs(t - signal) <= 2000 and (t < signal) == (side == "before")
        ]
        closest = min(window, key=lambda e: abs(e[0] - signal), default=None)
        out[side] = dict(
            count=len(window),
            shares=round(sum(e[2] for e in window), 6),
            nearest_ms=closest[0] - signal if closest else None,
            nearest_receipt_ms=closest[1] - signal if closest and closest[1] else None,
        )
    return out


def verify_unequal(root: Path, case: dict, audits: dict) -> None:
    t, slug, side = case["t"], case["market"], case["pm_side"]
    start = next(x for x in eligible_blocks(root) if x // 300 == t // 300000)
    path = root / "updown" / str(start)
    obj = read(path / "btc.json")
    market = next(m for m in obj["markets"] if m["slug"] == slug)
    raw = (path / "btc.pm.prints").read_bytes()
    if sha256(raw).hexdigest() != obj["pm"]["prints_sha256"]:
        raise ValueError("Mismatched Polymarket prints")
    pm = [
        (stamp, receipt, size)
        for receipt, _, (token, stamp, action, p, size) in json.loads(raw)
        if token == market[side] and action == "BUY" and p <= 0.01
    ]
    partner = slug.replace("updown", "up-or-down").replace("m-", "-min-")
    raw = (root / "updown_limitless" / f"{partner}.audit.json").read_bytes()
    audit = audits[slug]
    if sha256(raw).hexdigest() != audit["sha256"]:
        raise ValueError("Mismatched Limitless prints")
    opposite = "Down" if side == "up" else "Up"
    lm = [
        (stamp, None, size)
        for stamp, token, action, p, size in json.loads(raw)["trades"]
        if token == opposite and action == "Buy" and p <= case["dex_limit"]
    ]
    case.update(
        pm_buys=nearby(pm, t),
        lm_buys=nearby(lm, t),
        lm_events_in_market=audit["events"],
        winner=audit["winner"],
        remaining_s=(market["end"] * 1000 - t) / 1000,
    )


def audits(run: Path) -> dict:
    root = run / "data/live/updown_limitless"
    expected = {
        m["external_slug"]
        for p in (root / "rest").glob("*/btc.json")
        for m in read(p)["markets"]
    }
    entries = {}
    for path in sorted(root.glob("*.audit.json")):
        a = read(path)
        verify_pair(a)
        if len(a["trades"]) != a["total"]:
            raise ValueError("Incomplete trade history")
        slug = a["slug"].replace("up-or-down", "updown").replace("-min-", "m-")
        entries[slug] = dict(
            winner=a["pm"],
            pm_strike=a["pm_strike"],
            lm_strike=a["lm_strike"],
            ordered={
                side: ordered_strikes(
                    dict(strike=a["pm_strike"]), dict(strike_text=a["lm_strike"]), side
                )
                for side in ("up", "down")
            },
            events=a["total"],
            during_capture=a["trades_during_capture"],
            largest=max((t[-1] for t in a["trades"]), default=None),
            sha256=sha256(path.read_bytes()).hexdigest(),
        )
    if set(entries) != expected:
        raise ValueError(
            f"Unmatched or pending settlements: {sorted(expected ^ set(entries))}"
        )
    return entries


def check_sources(source: dict, valid: set[int]) -> None:
    expected = {
        f"data/live/{folder}/{t}/btc.json"
        for t in valid
        for folder in ("updown", "updown_limitless/rest")
    }
    if set(source) != expected:
        raise ValueError("Replay and eligible blocks differ")


def analyse(root: Path, audits: dict, full: bool) -> dict:
    out = root / "data/results"
    valid = eligible_blocks(root / "data/live")
    timing = [
        read(p) for p in sorted((root / "data/live/updown_timing").glob("*.json"))
    ]
    residuals = [
        abs(x["end_minus_anchor_ms"])
        for x in timing
        if x["end_minus_anchor_ms"] is not None
    ]
    stats = dict(
        blocks=len(timing),
        eligible=len(valid),
        max_end_error_ms=max(residuals, default=None),
        median_end_error_ms=median(residuals) if residuals else None,
        timing=[
            dict(
                start=a["start"],
                end_error_ms=a["end_minus_anchor_ms"],
                applied_ms=a.get("applied_ms", 0),
                checks=len(a.get("applied_probes", [])),
                reserve_frames=a.get("reserve", {}).get("extra_rows", 0),
            )
            for a in timing
        ],
    )
    raw = (out / "updown_pairs_0.json").read_bytes()
    book = json.loads(raw)
    check_sources(book["sources"], valid)
    stats["pairs_sha256"] = sha256(raw).hexdigest()
    stats["pm_capped"] = sum(
        v["capped"] for k, v in book["sources"].items() if "/updown/" in k
    )
    stats["visibility"] = {
        k: {a: v[a] for a in ("full", "positive", "first_signals", "delays")}
        for k, v in book["summary"].items()
        if k.startswith("cross_equal_") or k.endswith("_50")
    }
    stats["persistence"] = {}
    for n in (10, 50, 100) if full else (50,):
        suffix = "" if n == 50 else f"_q{n}"
        replay = read(out / f"updown_persistence_0{suffix}.json")
        if replay["input_sha256"] != stats["pairs_sha256"]:
            raise ValueError("Stale persistence replay")
        cases = replay["cases"]
        for case, signal in zip(
            cases,
            book["summary"].get(f"cross_equal_{n}", {}).get("strict_first", []),
            strict=True,
        ):
            if signal["t"] != case["t"] or case["market"] != signal[case["pm"]]:
                raise ValueError("Stale signal match")
            case["remaining_s"] = signal["remaining_s"]
            case["ordered_strikes"] = audits[case["market"]]["ordered"][case["pm"]]
        later = [x for x in cases if int(x["market"].split("-")[-1]) >= HOLDOUT]
        stats["persistence"][n] = dict(
            total=confirmed_risk(cases),
            holdout=confirmed_risk(later),
            ordered=confirmed_risk([c for c in cases if c["ordered_strikes"]]),
            cases=cases,
        )
    if full:
        retention = read(out / "updown_retention.json")
        if valid != {r["start"] for r in retention["blocks"] if r["valid"]}:
            raise ValueError("Stale retention statistics")
        stats["retention"] = retention["summary"]
        pm = read(out / "updown_pm_prints.json")
        if pm["eligible_blocks"] != len(valid):
            raise ValueError("Missing trade brackets")
        stats["pm"] = {
            k: pm[k]
            for k in ("eligible_blocks", "used_blocks", "summary", "guard_10ms")
        }
        lm = read(out / "updown_prints.json")
        if len(lm["markets"]) != len(audits):
            raise ValueError("Incomplete public trade check")
        stats["limitless"] = {
            k: lm[k] for k in ("counts", "summary", "by_duration", "audit_states")
        }
    if root != RUN:
        sec = read(out / "updown_confirmed.json")
        check_sources(sec["sources"], valid)
        stats["secondary"] = {}
        stats["independent_depth"] = sec["isolated_depth"]
        stats["unequal"] = sec["unequal"]
        for case in stats["unequal"]:
            verify_unequal(root / "data/live", case, audits)
        for n, cases in sec["cases"].items():
            for c in cases:
                a = audits[c["market"]]
                c["lm_events_in_market"] = a["events"]
                if "pm_cost" in c:
                    c["unhedged_settlement_usd"] = round(
                        (c["shares"] if c["side"].title() == a["winner"] else 0)
                        - c["pm_cost"],
                        6,
                    )
            stats["secondary"][n] = dict(
                total=credit(cases),
                risk=execution_risk(cases),
                holdout=credit([r for r in cases if r["start"] >= HOLDOUT]),
                ordered=credit([r for r in cases if r["ordered_strikes"]]),
                cases=cases,
            )
    return stats


def shares(row: dict) -> tuple[float, float, float]:
    total, known, full = (row[k] for k in ("starts", "known", "full"))
    if not 0 <= full <= known <= total or total <= 0:
        raise ValueError("Missing or inconsistent depth counts")
    return (
        100 * full / total,
        100 * (known - full) / total,
        100 * (total - known) / total,
    )


def draw(history: dict, depth: dict, destination: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch

    dark, green, red, grey = "#18334A", "#12766C", "#CE623D", "#DCE4EC"
    fig, (a, b) = plt.subplots(2, 1, figsize=(10, 7.4))
    fig.subplots_adjust(left=0.245, right=0.89, top=0.835, bottom=0.14, hspace=0.99)
    fig.text(
        0.04,
        0.936,
        "BTC Up/Down    |    Sichtbare Tiefe und gemeldete Abschlüsse",
        color=dark,
        weight="bold",
        fontsize=16,
    )
    fig.text(
        0.04,
        0.884,
        "50 Stück zum ursprünglichen Limit nach der Verzögerung",
        weight="bold",
        color=dark,
        fontsize=12,
    )
    labels = [
        "Polymarket 5m   ·   200 ms",
        "Polymarket 15m   ·   200 ms",
        "Limitless 5m   ·   300 ms",
        "Limitless 15m   ·   550 ms",
    ]
    for i, key in enumerate(
        ("pm_5m_50", "pm_15m_50", "limitless_5m_50", "limitless_15m_50")
    ):
        r = depth[key]
        x = 0
        for v, color in zip(shares(r), (green, red, grey)):
            a.barh(i, v, left=x, color=color, height=0.61)
            if v >= 10:
                a.text(
                    x + v / 2,
                    i,
                    f"{v:.1f} %",
                    va="center",
                    ha="center",
                    color=dark if color == grey else "white",
                    fontsize=9,
                    weight="bold",
                )
            x += v
        a.text(
            102,
            i,
            f"n = {r['starts']:,}".replace(",", "’"),
            va="center",
            color=dark,
            fontsize=9,
        )
    a.set_xlim(0, 100)
    a.set_yticks(range(4), labels)
    a.legend(
        handles=[
            Patch(color=c, label=s)
            for c, s in zip(
                (green, red, grey), ("Voll sichtbar", "Zu wenig", "Unbekannt")
            )
        ],
        ncol=3,
        loc="upper left",
        bbox_to_anchor=(-0.02, -0.02),
        frameon=False,
    )
    fig.text(
        0.04,
        0.505,
        "Stichprobe alle 1 s am 18.12.2026. Erneut sichtbare Mengen können von anderen Anbietern stammen.",
        fontsize=9.5,
        color=dark,
    )
    fig.text(
        0.04,
        0.435,
        "Limitless-Märkte mit mindestens einem Abschluss der jeweiligen Grösse",
        weight="bold",
        color=dark,
        fontsize=12,
    )
    labels = []
    for i, (term, q) in enumerate(
        (
            ("5m", "10"),
            ("15m", "10"),
            ("5m", "50"),
            ("15m", "50"),
            ("5m", "100"),
            ("15m", "100"),
        )
    ):
        d = history[term]
        ratio = d["pct_ge"][q]
        b.barh(i, ratio, color=dark if term == "5m" else "#447CA0", height=0.66)
        b.text(
            ratio + 0.35,
            i,
            f"{d['markets_ge'][q]} / {d['contracts']}    ({ratio:.2f} %)",
            va="center",
            color=dark,
            fontsize=9,
        )
        labels.append(f"{term}   ·   ab {q} Stück")
    b.set_xlim(0, max(v["pct_ge"]["10"] for v in history.values()) * 1.43)
    b.set_yticks(range(6), labels)
    for ax in (a, b):
        ax.spines[:].set_visible(False)
        ax.invert_yaxis()
        ax.set_xticks([])
        ax.tick_params(axis="y", length=0, labelsize=9.5, pad=9, colors=dark)
    fig.text(
        0.04,
        0.065,
        "9. bis 18.12.2026, je 11 Uhr UTC. Einschliesslich Märkten ohne Abschluss. Kauf und Verkauf.",
        fontsize=9.5,
        color=dark,
    )
    fig.text(
        0.04,
        0.032,
        "Die beiden Messungen erlauben keine Schätzung der eigenen Ausführungswahrscheinlichkeit.",
        fontsize=9.5,
        color=dark,
    )
    fig.savefig(destination, dpi=145)
    plt.close(fig)


def main() -> None:
    old = read(ROOT / "data/results/updown_history.json")
    entries = audits(RUN)
    weeks = [read(ROOT / f"data/results/updown_week{s}.json") for s in ("_5m", "")]
    combined = {f"{w['minutes']}m": combine(old, w) for w in weeks}
    last = RUN / "last"
    extra = audits(last)
    if set(extra) & set(entries) or len(entries) != 18 or len(extra) != 4:
        raise ValueError("Missing or overlapping capture")
    result = dict(
        method="docs/project/BTC_DEPTH_2026-12-18.md",
        nine_days=combined,
        timing_nine_days={f"{w['minutes']}m": timed_activity(old, w) for w in weeks},
        total_unique=len(entries)
        + len(extra)
        + sum(r["contracts"] for r in combined.values()),
        historical_rate={
            k: intervals(old[k], s) for k, s in (("5m", 300), ("15m", 900))
        },
        contracts=Counter(k.split("-")[2] for k in entries),
        settlement=entries,
        events=sum(a["events"] for a in entries.values()),
        events_in_capture=sum(a["during_capture"] for a in entries.values()),
        start_only=analyse(RUN, entries, False),
        recalibrated=analyse(RUN / "forward", entries, True),
        supplemented=analyse(RUN / "extended", entries, False),
        last_settlement=extra,
        last=analyse(last / "extended", extra, False),
    )
    path = ROOT / "data/results/updown_btc_depth_20261218.json"
    path.write_text(
        json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    draw(
        combined, result["recalibrated"]["independent_depth"], path.with_suffix(".png")
    )
    print(result["contracts"], result["events_in_capture"])
    for name in ("start_only", "recalibrated", "supplemented"):
        a = result[name]
        print(name, a["eligible"], a["persistence"][50]["total"])


if __name__ == "__main__":
    main()
