"""Post-study sensitivity. No new signal, book retrieval or order access."""

from collections import Counter
import json
from pathlib import Path

import numpy as np

from operations.analysis.updown_btc10_control import summary
from operations.analysis.updown_ten_live import load
from operations.analysis.updown_ten import compare


def combined_depth(reports: list[dict]) -> dict:
    markets = set()
    starts, full = Counter(), Counter()
    for r in reports:
        if markets.intersection(r["contracts"]):
            raise ValueError("Repeated contract")
        markets.update(r["contracts"])
        for k, v in r["depth"].items():
            starts[k] += v["starts"]
            full[k] += v["full"]
    return {
        k: dict(full=full[k], starts=n, full_pct_all=round(100 * full[k] / n, 2))
        for k, n in starts.items()
    }


def offset(events: list[dict], prints: list[dict]) -> dict:
    """Only offset 5m starts. Charge uncertain purchases before block resampling."""
    rows = [e for e in events if e["minutes"] == 5 and e["start"] % 900]
    if not rows or len({e["start"] for e in rows}) != len(rows):
        raise ValueError("Missing or repeated scheduled markets")
    result = summary(rows, "200ms")
    quarters = dict(result["quarters_usd"])
    trades = {p["market"]: p for p in prints}
    corroborated = 0
    for e in rows:
        status = e.get("trials", {}).get("200ms", e["decision"])["status"]
        if status == "observed":
            p = trades.get(e["decision"]["market"])
            if not p or not p["covered"]:
                raise ValueError("Missing print comparison")
            corroborated += int(p["checked_single"])
        elif status == "unknown_pm":
            key = str(e["start"] // 900 * 900)
            quarters[key] = round(quarters[key] - e["max_cost_usd"], 8)
    if (
        result["unsettled"]
        or abs(sum(quarters.values()) - result["unknown_charged_net_usd"]) > 1e-6
    ):
        raise ValueError("Invalid quarter totals")
    v = sorted(quarters.values(), reverse=True)
    rng = np.random.default_rng(20261220)
    totals = rng.choice(v, size=(100_000, len(v))).sum(axis=1)
    return dict(
        result,
        matching_public_buy=corroborated,
        charged_quarters_usd=quarters,
        positive_quarters=sum(p > 0 for p in v),
        without_best_quarter_usd=round(sum(v[1:]), 6),
        without_best_two_quarters_usd=round(sum(v[2:]), 6),
        resampled_totals_usd=np.quantile(totals, [0.025, 0.975]).round(6).tolist(),
    )


def evidence(root: Path) -> dict:
    first = load(root / "updown_ten_20261219.json")
    repeat = load(root / "updown_ten_repeat_20261220.json")
    control = load(root / "updown_btc10_control_20261220.json")
    prints = load(root / "updown_control_prints_20261220.json")
    reports = [first, repeat["pairs"]]
    cases = [c for r in reports for c in r["cases"]]
    return dict(
        contracts=Counter(s.split("-")[2] for r in reports for s in r["contracts"]),
        matching_outcomes=sum(r["matching_outcomes"] for r in reports),
        depth=combined_depth(reports),
        public_buys=sum(r["buy_check"]["buys"] for r in reports),
        public_ge10=sum(r["buy_check"]["buys_ge10"] for r in reports),
        all=compare(cases),
        ordered=compare([c for c in cases if c["ordered_strikes"]]),
        offset_5m=offset(
            control["events"] + repeat["live"]["events"],
            prints["holdout"]["events"] + prints["repeat"]["events"],
        ),
        scope="Two time windows only. Resample charged quarter totals with replacement. Selection and serial dependence are not corrected.",
    )


if __name__ == "__main__":
    root = Path("data/results")
    result = evidence(root)
    (root / "updown_ten_evidence_20261220.json").write_text(
        json.dumps(result, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    print(result["offset_5m"])
    print("cross venue", result["all"]["stress_usd"], result["ordered"]["stress_usd"])
