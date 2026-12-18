"""Assemble the three dated persistence runs and independent public checks, offline."""

from collections import Counter
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FRESH = ROOT / "data/live/updown_20261218"


def read(path: Path) -> dict:
    return json.loads(path.read_bytes())


def totals(rows: list[dict]) -> dict:
    known = [r["net"] for r in rows if r["net"] is not None]
    missing = [r["max_leg_at_limit"] for r in rows if r["status"] == "unknown"]
    return dict(
        signals=len(rows),
        launched=sum("decision_ms" in r for r in rows),
        status=Counter(r["status"] for r in rows),
        known_usd=round(sum(known), 6) if known else None,
        unknown_full_loss_usd=round(sum(known) - sum(missing), 6)
        if known or missing
        else None,
    )


def public_activity(audit: dict) -> dict:
    trades = audit["trades"]
    if len(trades) != audit["total"] or not audit["exact_tokens_and_source"]:
        raise ValueError("Unverified or truncated public activity")
    pm, lm = audit["pm"], audit["lm"]
    return dict(
        slug=audit["slug"],
        pm=pm,
        lm=lm,
        match=pm == lm if pm and lm else None,
        count=len(trades),
        largest=max((t[4] for t in trades), default=None),
        at_least_50=sum(t[4] >= 50 for t in trades),
    )


def sample(root: Path, offset: int, size: int = 50) -> dict:
    from hashlib import sha256

    base = root / "data/results"
    tag = "" if size == 50 else f"_q{size}"
    replay = read(base / f"updown_persistence_{offset}{tag}.json")
    suffix = f"_{offset}" if offset != 600 else ""
    source = (base / f"updown_pairs{suffix}.json").read_bytes()
    if sha256(source).hexdigest() != replay["input_sha256"]:
        raise ValueError("Persistence summary predates replay")
    inputs = json.loads(source)
    summary = inputs["summary"]
    sizes = {
        k: {f: d[f] for f in ("visible", "full", "positive", "first_signals")}
        for k, d in summary.items()
        if k.startswith("cross_equal_")
    }
    cases = replay["cases"]
    if len(cases) != len(
        summary.get(f"cross_equal_{size}", {}).get("strict_first", [])
    ):
        raise ValueError("Case count mismatch")
    return dict(
        offset_ms=offset,
        shares=size,
        replay_sha256=replay["input_sha256"],
        sizes=sizes,
        **totals(cases),
        cases=cases,
    )


def main() -> None:
    dex = FRESH / "data/live/updown_limitless"
    validation = read(dex / "validation.json")
    check = read(FRESH / "wscheck/aggregate.json")
    audits = [public_activity(read(p)) for p in sorted(dex.glob("*.audit.json"))]
    if len(audits) != 8 or len(validation["files"]) != 6:
        raise ValueError("Missing capture or settlement metadata")
    stats = read(
        FRESH
        / "wscheck"
        / f"normal-{validation['rest_rows']}-{sum(a['count'] for a in audits)}.json"
    )
    new = [sample(FRESH, ms) for ms in (1404, 1431, 6)]
    sizes = [sample(FRESH, 1431, n) for n in (10, 100)]
    for case in sizes[-1]["cases"]:
        if part := case.get("partial"):
            price = case["dex_limit"]
            # Per-share proceeds at the limit in the adverse common resolution.
            margin = 1 - price * (1 + 0.05 * (1 - price))
            part["break_even_shares_at_both_limits"] = round(
                case["pm_limit_cost"] / margin, 6
            )
            part["net_at_both_limits"] = round(
                part["shares"] * margin - case["pm_limit_cost"], 6
            )
    launches = [c for c in new[1]["cases"] if "decision_ms" in c]
    if not all(
        c["status"] == "pair" and "pm_first" in c and c["t"] + 5000 < 1797590579408
        for c in launches
    ):
        raise ValueError("Review the one-leg scenario and the clock jump")
    source = read(FRESH / "data/results/updown_pairs_1404.json")["sources"]
    if len(source) != 12:
        raise ValueError("Expected both venues and both coins in all three blocks")
    out = {
        "method": "docs/project/UPDOWN_2026-12-18.md",
        "original": [sample(ROOT, ms) for ms in (600, 620)],
        "repeat": [
            sample(ROOT / "data/live/updown_validation", ms) for ms in (600, 655)
        ],
        "fresh": new,
        "size_sensitivity": sizes,
        "fresh_1431_pm_total_loss_usd": round(-sum(c["pm_cost"] for c in launches), 6),
        "fresh_1431_limits_usd": round(sum(c["net_at_limits"] for c in launches), 6),
        "clock": [
            {
                k: [d["offset_median_ms"], d["median_ms"]]
                for k, d in read(p / "data/results/updown_clock.json")["probes"].items()
            }
            for p in (FRESH, FRESH / "clock_second", FRESH / "clock_end")
        ],
        "capture": {k: v for k, v in validation.items() if k.startswith("rest_")},
        "sources": source,
        "public": audits,
        "public_totals": dict(
            events=sum(a["count"] for a in audits),
            at_least_50=sum(a["at_least_50"] for a in audits),
            equal_payouts=sum(a["match"] is True for a in audits),
        ),
        "ws_check": check,
        "trade_check": {k: stats[k] for k in ("counts", "summary", "trade_count")},
        "timely_examples": [
            dict(
                slug=e["slug"], event=e["event"], comparison=e["scenarios"]["adaptive"]
            )
            for e in stats["events"]
            if e["scenarios"]["adaptive"].get("within_1s")
        ],
    }
    target = ROOT / "data/results/updown_followup_20261218.json"
    target.write_text(
        json.dumps(out, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    for key in ("original", "repeat", "fresh"):
        print(key, [totals(r["cases"]) for r in out[key]])
    print(out["capture"], out["public_totals"])


if __name__ == "__main__":
    main()
