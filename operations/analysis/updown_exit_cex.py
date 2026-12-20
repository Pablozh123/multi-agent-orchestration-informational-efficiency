"""Compare holding PM with a linear perpetual, only on simultaneous known books."""

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from statistics import median

from operations.analysis import updown_cex_hedge as cex
from operations.analysis import updown_depth_december as december
from operations.analysis.updown_depth_filter import select
from operations.analysis.updown_sizes import trial
from operations.analysis.updown_reclock import digest, timeline

OUT = Path("data/results/updown_exit_cex_20261220.json")
SIZES = (10, 25, 50, 100)


def run(e: dict, n: int, tape: list, terms: dict, delay: int, per_share: int) -> dict:
    pm = trial(e, n, 200)
    if pm["status"] != "filled":
        return dict(status="pm_" + pm["status"])
    sig = e["signal"]
    case = dict(
        t=sig["t"],
        side=sig["side"],
        end_ms=(e["start"] + 300) * 1000,
        pm_cost=pm["cost"],
        winner=e["winner"],
    )
    trade = cex.hedge(case, tape, terms, delay, n * per_share)
    # The original ten-share helper accounts for a fixed ten-unit payout.
    # Only the linear leg is size-independent. Score the actual PM lot here.
    if trade["status"] == "both":
        trade.update(
            bare_pm_usd=round(pm["net"], 8),
            combined_at_par=round(pm["net"] + trade["net_usdt"], 8),
        )
    return dict(trade, pm_cost_usd=pm["cost"], pm_fee_usd=round(pm["fee"], 8))


def compare(events: list, books: dict, n: int, delay: int, per_share: int) -> dict:
    if len({e["start"] for e in events}) != len(events) or len(
        select(events, 500)
    ) != len(events):
        raise ValueError("Duplicated or ineligible PM decisions")
    if n not in SIZES or delay not in (600, 2000) or per_share not in (1, 100):
        raise ValueError("Unexpected scenario")
    common = []
    runs = {v: {} for v in books}
    for e in events:
        key = str(e["start"])
        for v, (tape, terms) in books.items():
            runs[v][key] = run(e, n, tape, terms, delay, per_share)
        if all(r[key]["status"] == "both" for r in runs.values()):
            common.append(key)
    venues = {}
    for v, trades in runs.items():
        rows = [trades[k] for k in common]
        stats = cex.totals(rows)
        if rows:
            stats.update(
                pm_fee_usd=round(sum(r["pm_fee_usd"] for r in rows), 8),
                median_entry_ms=median(r["entry_ms"] for r in rows),
                median_exit_ms=median(r["exit_ms"] for r in rows),
                median_notional_usdt=median(r["notional_usdt"] for r in rows),
            )
        venues[v] = dict(
            statuses=Counter(r["status"] for r in trades.values()),
            paired=stats,
            records=trades,
        )
    return dict(
        shares=n,
        delay_ms=delay,
        target_usdt_per_share=per_share,
        selected=len(events),
        common=len(common),
        common_starts=common,
        venues=venues,
    )


def verified(study: dict) -> dict:
    """Recreate receipt time from the original anchor and then-available probes."""
    first = study["venues"]["binance"]
    a = first["anchor"]
    lo = a["utc_ms"]
    ns_end = a["origin_ns"] + (first["until"] - lo) * 1e6
    probes = [
        json.loads(p.read_bytes())
        for p in sorted((cex.PM / "data/live/updown_timing/live").glob("*.json"))
        if a["origin_ns"] <= int(p.stem) < ns_end
    ]
    if (
        sha256(json.dumps(probes, sort_keys=True).encode()).hexdigest()
        != study["probes_sha256"]
    ):
        raise ValueError("Clock probes changed")
    end = timeline(a, probes)(first["until"])
    result = {}
    for name in ("binance", "okx"):
        saved = study["venues"][name]
        meta = json.loads((cex.ROOT / f"{name}.json").read_bytes())
        funding = json.loads((cex.ROOT / f"{name}.funding.json").read_bytes())
        if (
            meta["venue"] != name
            or meta["anchor"] != a
            or meta["until"] != first["until"]
            or any(saved[k] != v for k, v in meta.items())
            or funding != saved["funding"]
            or funding["at_ms"] < end
            or min(funding["events"]) >= lo
            or any(lo <= t <= end for t in funding["events"])
        ):
            raise ValueError("Changed or incomplete CEX evidence")
        tape = cex.read_books(cex.ROOT, meta, probes)
        if (
            tape[0].received != saved["first_ms"]
            or tape[-1].received != saved["last_ms"]
        ):
            raise ValueError("Clock reconstruction differs")
        result[name] = (tape, meta["terms"])
    return result


def analyse() -> dict:
    study = json.loads(cex.OUT.read_bytes())
    source = json.loads(december.OUT.read_bytes())
    books = verified(study)
    lo = max(t[0].received for t, _ in books.values())
    hi = min(t[-1].received for t, _ in books.values())
    begin = (lo + 299999) // 300000 * 300
    end = hi // 300000 * 300
    folder = december.PERIODS["earlier_19"][0]
    events, proofs = december.sample(
        december.DATA / folder / "extended/data/live", begin, end
    )
    expected = [
        r
        for r in source["periods"]["earlier_19"]["evidence"]
        if begin <= r["start"] < end
    ]
    if not proofs or proofs != expected:
        raise ValueError("PM depth or resolution differs")
    chosen = select(events, 500)
    basis = {}
    for v, (tape, _) in books.items():
        tests = []
        for r in proofs:
            if r.get("depth", 0) < 500:
                continue
            settlement = r["settlement"]
            s = r["start"]
            diag = cex.basis(
                tape,
                s * 1000,
                (s + 300) * 1000,
                settlement["strike"],
                settlement["final"],
            )
            tests.append(dict(start=s, winner=settlement["winner"], **diag))
        valid = [r for r in tests if r["twap_side"]]
        basis[v] = dict(
            minutes=len(valid),
            different=sum(r["twap_side"] != r["winner"] for r in valid),
            median_absolute_gap_at_par=median(
                abs(r["twap_minus_pm_final"]) for r in valid
            )
            if valid
            else None,
            markets=tests,
        )
    scenarios = {
        f"{n}_{delay}ms_{unit}": compare(chosen, books, n, delay, unit)
        for n in SIZES
        for delay in (2000, 600)
        for unit in (1, 100)
    }
    return dict(
        method="docs/project/BTC_EXIT_CEX_2026-12-20.md",
        scope="Known December overlap only. No order submission.",
        first_common_ms=lo,
        last_common_ms=hi,
        scheduled=len(proofs),
        signals=len(events),
        selected=len(chosen),
        fee_per_cex_side_bp=5,
        pm_delay_ms=200,
        pm_input_sha256=digest(december.OUT),
        cex_input_sha256=digest(cex.OUT),
        records=proofs,
        basis=basis,
        scenarios=scenarios,
    )


if __name__ == "__main__":
    result = analyse()
    OUT.write_text(
        json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf8"
    )
    print(result["scheduled"], result["signals"], result["selected"])
