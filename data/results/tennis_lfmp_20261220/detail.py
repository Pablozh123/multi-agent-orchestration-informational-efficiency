from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from collect import ROOT, get, load, save, utc

ms = load("money.json")
rs = load("res.json")
fair = [
    m
    for m in ms
    if "last fair market price" in m["description"].lower()
    and m["closed"]
    and rs[m["conditionId"]]["status"] == "resolved"
    and all(rs[m["conditionId"]]["payouts"] or [0])
]


def detail(m):
    item = m["conditionId"]
    assert len(item) == 66 and item.startswith("0x")
    key = f"{item}.json"
    if (ROOT / key).exists():
        return
    params = dict(condition=item, limit=50, taker_only="true")
    trades = []
    for i in range(100):
        page = get("trades", params)
        for row in page["data"]:
            assert (
                row["condition_id"] == item
                and row["outcome_index"] in (0, 1)
                and 0 < float(row["price"]) < 1
                and float(row["size"]) > 0
                and row["side"] in ("BUY", "SELL")
            )
            trades.append(
                {
                    k: row[k]
                    for k in ("outcome_index", "side", "price", "size", "timestamp")
                }
            )
        if not page["pagination"].get("next_cursor"):
            assert not page["pagination"].get("has_more")
            break
        params["cursor"] = page["pagination"]["next_cursor"]
    else:
        raise ValueError("cap")
    end = int(datetime.fromisoformat(m["closedTime"]).timestamp()) + 180
    start = int(datetime.fromisoformat(m["createdAt"]).timestamp()) - 120
    series = []
    for token in m["positionIds"]:
        data = []
        for a, b in [(start, end)]:
            p = dict(token_id=token, start=a, end=b, bucket_seconds=60)
            for _ in range(16):
                page = get("prices-history", p)
                data.extend(page["data"])
                if not page.get("pagination", {}).get("next_cursor"):
                    break
                p["cursor"] = page["pagination"]["next_cursor"]
            else:
                raise ValueError("cap")
        series.append(data)
    save(key, dict(observed=utc(), trades=trades, histories=series))
    print(m["slug"], len(trades), [len(x) for x in series], flush=True)


if __name__ == "__main__":
    with ThreadPoolExecutor(3) as pool:
        list(
            pool.map(
                detail,
                sorted(fair, key=lambda m: float(m["volumeNum"] or 0), reverse=True),
            )
        )
