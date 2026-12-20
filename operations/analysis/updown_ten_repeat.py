"""Run the frozen control on omitted slots and a new, disjoint BTC hour."""

import json
from operations.analysis.updown_btc10_control import analyse, BEGIN
from operations.analysis.updown_ten_live import REPO, study

DATA = REPO / "data/live"
HOUR = 1797732000
BASE = DATA / "btc10_check_20261220"
HISTORY = {
    "dec18": ("btc_depth_20261218", 1797592500, 1797596100),
    "dec18_last": ("btc_depth_20261218/last", 1797596100, 1797597000),
    "omitted": ("btc10_20261219", 1797720900, BEGIN),
}


def historical() -> dict:
    return {
        key: analyse(DATA / folder / "extended/data/live", begin, end)
        for key, (folder, begin, end) in HISTORY.items()
    }


def replication() -> dict:
    live = analyse(BASE / "extended/data/live", HOUR, HOUR + 3600)
    if not live["complete"]:
        raise ValueError("Missing controls or unresolved live contracts")
    pairs = study(BASE, False, HOUR, 12)
    if pairs["contract_counts"] != {"5m": 12, "15m": 4}:
        raise ValueError("Incomplete cross-venue replication")
    return dict(
        protocol="docs/project/BTC10_WIEDERHOLUNG_2026-12-20.md",
        live=live,
        pairs=pairs,
        retrospective=historical(),
    )


if __name__ == "__main__":
    out = REPO / "data/results/updown_ten_repeat_20261220.json"
    result = replication()
    out.write_text(
        json.dumps(result, allow_nan=False, indent=2) + "\n", encoding="utf-8"
    )
    print(result["live"]["groups"]["5m_only"]["200ms"])
