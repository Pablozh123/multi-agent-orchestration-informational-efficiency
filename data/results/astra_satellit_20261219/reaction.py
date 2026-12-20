"""Exploratory minute grid for the eight price-based indications. No source-causal claim."""

import csv
from datetime import date
from decimal import Decimal

import duckdb
import pandas as pd
from archive import ROOT, at
from depth import expand, read_events, state


def main() -> None:
    signals = pd.read_csv(ROOT / "orders.csv", dtype={"anchor": str}).query(
        "model=='p_move' and anchor=='0'"
    )
    with (ROOT / "targets.csv").open() as f:
        targets = {t["condition"]: t for t in csv.DictReader(f)}
    grid = []
    summary = []
    with duckdb.connect(config={"threads": 3}) as con:
        for r in signals.itertuples():
            t = targets[r.condition]
            source = read_events(con, r.day, [t])[bytes.fromhex(r.condition[2:])]
            events = expand(source, int(t["yes"]), int(t["no"]))[r.side]
            start = int(at(date.fromisoformat(r.day)).timestamp() * 1000)
            for delay in range(-600, 2041, 60):
                row = state(events, start + delay * 1000, Decimal(t["fee"]))
                grid.append(dict(day=r.day, s=r.s, side=r.side, sec=delay, **row))
    g = pd.DataFrame(grid)
    g["mid"] = (g.bid.astype(float) + g.ask.astype(float)) / 2
    g["unit"] = g.vwap10.astype(float) + g.fee10.astype(float) / 10
    g.to_csv(ROOT / "minute_grid.csv", index=False)
    for r in signals.itertuples():
        a = g[(g.day == r.day) & (g.s == r.s) & (g.sec >= 0)].set_index("sec")
        p0 = a.mid[0]
        end = a.mid[2040]
        diff = end - p0
        crossed = (a.mid - p0) / diff >= 0.5 if abs(diff) > 1e-9 else None
        first = crossed.idxmax() if crossed is not None and crossed.any() else None
        valid = a.unit < r.fair
        summary.append(
            dict(
                day=r.day,
                s=r.s,
                start=p0,
                end=end,
                first_half_s=first,
                reversal=bool((~crossed.loc[first:]).any())
                if first is not None
                else None,
                valid_min=a.mid.count(),
                cost_points=a.unit.count(),
                below=sum(valid),
                first_below_s=valid.idxmax() if valid.any() else None,
                minimum=a.unit.min(),
            )
        )
    df = pd.DataFrame(summary)
    print(df.round(6).to_string(index=False))
    print(
        g[
            (g.day == "2026-12-02")
            & (g.s == "SEA")
            & (g.sec.isin([-600, -300, -60, 0, 300, 900, 1800, 1860, 1920, 2040]))
        ][["sec", "bid", "ask", "ask_size", "unit", "mid"]].to_string(index=False)
    )
    df.to_csv(ROOT / "reaction.csv", index=False)


if __name__ == "__main__":
    main()
