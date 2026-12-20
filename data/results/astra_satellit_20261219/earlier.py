"""Post-hoc earlier time check with older completed price interval, new book cutoffs."""

import csv
from datetime import date
from decimal import Decimal

import duckdb
import pandas as pd
from archive import ROOT, at
from depth import expand, read_events, state


def compare() -> None:
    with (ROOT / "targets.csv").open() as f:
        targets = {t["condition"]: t for t in csv.DictReader(f)}
    df = pd.read_csv(ROOT / "prior_price.csv")
    rows = []
    with duckdb.connect(config={"threads": 3}) as con:
        for day, g in df.groupby("day"):
            raw = read_events(con, day, [targets[k] for k in g.condition])
            for r in g.itertuples():
                t = targets[r.condition]
                events = expand(
                    raw[bytes.fromhex(r.condition[2:])], int(t["yes"]), int(t["no"])
                )
                for minute in [20, 24, 25]:
                    clock = int(
                        at(date.fromisoformat(day), 11, minute).timestamp() * 1000
                    )
                    for side, data in events.items():
                        quote = state(data, clock, Decimal(t["fee"]))
                        rows.append(
                            dict(day=day, s=r.s, minute=minute, side=side, **quote)
                        )
    q = pd.DataFrame(rows).merge(df, on=["day", "s"])
    q["cost"] = q.vwap10.astype(float) + q.fee10.astype(float) / 10
    q["net"] = 10 * (q.y.where(q.side == "YES", 1 - q.y) - q.cost)
    q.to_csv(ROOT / "earlier.csv", index=False)
    results = []
    for (minute), v in q.groupby("minute"):
        for model in ["p_station", "p_single", "p_move", "p_reverse"]:
            fair = v[model].where(v.side == "YES", 1 - v[model])
            ref = v.price.where(v.side == "YES", 1 - v.price)
            a = v[fair - ref >= 0.05]
            for limit in [0, 0.05]:
                candidates = a[fair[a.index] - a.cost > limit]
                results.append(
                    dict(
                        minute=minute,
                        model=model,
                        limit=limit,
                        signals=len(a),
                        visible=a.cost.count(),
                        n=len(candidates),
                        net=candidates.net.sum(),
                    )
                )
    result = pd.DataFrame(results)
    result.to_csv(ROOT / "earlier_summary.csv", index=False)
    print(result.round(5).to_string(index=False))
    print(
        q.query("s=='SEA' and day=='2026-12-02' and side=='YES'")[
            ["minute", "p_move", "p_reverse", "ask", "ask_size", "cost", "net"]
        ]
    )


if __name__ == "__main__":
    compare()
