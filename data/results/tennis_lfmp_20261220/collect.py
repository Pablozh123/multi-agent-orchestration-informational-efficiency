"""Public historical evidence, Swiss evening of 20 Dec. No accounts."""

import time
import json
from pathlib import Path
from datetime import datetime, timezone
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import requests

ROOT = Path("data/results/tennis_lfmp_20261220")
ROOT.mkdir(parents=True, exist_ok=True)


def utc():
    return datetime.now(timezone.utc).isoformat()


def save(name, x):
    (ROOT / name).write_text(
        json.dumps(x, ensure_ascii=False, allow_nan=False, indent=1) + "\n",
        encoding="utf8",
    )


def load(name):
    return json.loads((ROOT / name).read_text(encoding="utf8"))


def get(api, params):
    url = (
        "https://gamma-api.polymarket.com/events/keyset"
        if api == "events"
        else "https://data-api.polymarket.com/v2/" + api
    )
    for i in range(4):
        try:
            r = requests.get(url, params=params, timeout=22, allow_redirects=False)
            r.raise_for_status()
            return r.json()
        except requests.RequestException:
            if i == 3:
                raise
            time.sleep(1 + i)


def events():
    by_id = {}
    for closed in ["true", "false"]:
        p = dict(
            tag_id=864,
            closed=closed,
            order="endDate",
            ascending="false",
            limit=50,
            version=["v1", "v2"],
            end_date_min="2026-12-12T00:00:00Z",
        )
        for page in range(120):
            name = f"gamma-{closed}-{page:03}.json"
            if (ROOT / name).exists():
                a = load(name)
            else:
                j = get("events", p)
                assert len(j["events"]) <= 50
                rows = []
                for e in j["events"]:
                    for m in e["markets"]:
                        if (
                            not m.get("conditionId")
                            or m.get("sportsMarketType") != "moneyline"
                        ):
                            continue
                        row = {
                            k: m.get(k)
                            for k in "slug id description sportsMarketType conditionId createdAt outcomes positionIds clobTokenIds gameStartTime closedTime closed acceptingOrders feeSchedule feesEnabled secondsDelay outcomePrices version volumeNum orderMinSize".split()
                        }
                        row.update(
                            event=e["slug"],
                            event_id=e["id"],
                            title=e["title"],
                            score=e.get("score"),
                            ended=e.get("ended"),
                            enddate=e.get("endDate"),
                        )
                        rows.append(row)
                a = dict(
                    observed=utc(),
                    rows=rows,
                    n=len(j["events"]),
                    next=j.get("next_cursor"),
                )
                save(name, a)
            for m in a["rows"]:
                by_id[m["conditionId"]] = m
            if not a["next"]:
                break
            if a["next"] == p.get("after_cursor"):
                raise ValueError("cursor")
            p["after_cursor"] = a["next"]
        else:
            raise ValueError("page cap")
        print(closed, page + 1, len(by_id), flush=True)
    save("money.json", list(by_id.values()))


def resolutions():
    ms = load("money.json")
    ids = sorted({m["event_id"] for m in ms if m["closed"]})

    def part(n):
        name = f"res-{n:04}.json"
        if not (ROOT / name).exists():
            batch = ids[n : n + 18]
            j = get("resolutions", {"event_id": ",".join(batch)})
            assert not j.get("pagination", {}).get("next_cursor")
            wanted = {m["conditionId"] for m in ms if m["event_id"] in batch}
            save(
                name,
                dict(
                    observed=utc(),
                    rows=[
                        {
                            k: r.get(k)
                            for k in (
                                "condition_id",
                                "status",
                                "payouts",
                                "resolved_at",
                                "last_update_timestamp",
                                "price",
                                "resolution_source",
                                "was_disputed",
                                "was_arbitrated",
                                "market_type",
                            )
                        }
                        for r in j["data"]
                        if r["condition_id"] in wanted
                    ],
                ),
            )
        return load(name)["rows"]

    with ThreadPoolExecutor(4) as pool:
        rs = {
            r["condition_id"]: r
            for group in pool.map(part, range(0, len(ids), 18))
            for r in group
        }
    save("res.json", rs)
    print("total", len(rs), len(ids), Counter(x["status"] for x in rs.values()))
    print(
        "rules",
        Counter(
            ("last fair market price" in m["description"].lower(), m["closed"])
            for m in ms
        ),
    )
    for m in ms:
        r = rs.get(m["conditionId"], {})
        if (
            "last fair market price" in m["description"].lower()
            and r.get("payouts")
            and all(r["payouts"])
        ):
            print(m["slug"], m["score"], m["volumeNum"], r["payouts"], r["resolved_at"])


if __name__ == "__main__":
    events()
    resolutions()
