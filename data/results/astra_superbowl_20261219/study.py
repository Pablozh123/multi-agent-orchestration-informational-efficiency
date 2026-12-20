"""Only public, bounded, read-only evidence. Run in this directory."""

import json
from pathlib import Path
from datetime import datetime, UTC
from decimal import Decimal as D


def read(name: str):
    return json.loads(Path(name).read_bytes())


def markets(year: int) -> dict:
    return {
        m["groupItemTitle"].split(" (")[0]: m for m in read(f"{year}.json")["markets"]
    }


def clean(r: dict, m: dict) -> tuple:
    if (
        r.get("condition_id") != m["conditionId"]
        or r["side"] != "BUY"
        or r["slug"] != m["slug"]
    ):
        raise ValueError("trade identity")
    t, p, q, side = r["timestamp"], float(r["price"]), float(r["size"]), r["outcome"]
    assert type(t) is int and t > 0 and 0 < p < 1 and 0 < q < 1e9
    assert (
        r["token_id"]
        == json.loads(m["clobTokenIds"])[json.loads(m["outcomes"]).index(side)]
    )
    return t, p, q, side


def first(tape: list, cutoff: int) -> tuple | None:
    t = min((row[0] for row in tape if row[0] > cutoff), default=None)
    if t is not None:
        rows = [(p, q) for s, p, q in tape if s == t]
        return (
            t,
            min(p for p, q in rows),
            max(p for p, q in rows),
            round(sum(q for p, q in rows), 6),
        )


def depth(levels: list, quantity: int, rate: float) -> tuple | None:
    left, cost, fee = D(quantity), D(0), D(0)
    for price, size in sorted(levels):
        p, q = D(str(price)), min(D(str(size)), left)
        assert 0 < p < 1 and q > 0
        cost += p * q
        fee += p * q * (1 - p) * D(str(rate))
        left -= q
        if left == 0:
            return float(cost), float(fee), float((cost + fee) / quantity)


def iso(t: int) -> str:
    return datetime.fromtimestamp(t, UTC).isoformat()


def sec(s: str) -> int:
    return int(datetime.fromisoformat("2026-" + s + "+00:00").timestamp())


cases = {
    "Apple": "02-05T00:00",
    "Coinbase": "02-08T21:00",
    "Anthropic": "02-04T00:00",
    "Google": "02-05T00:00",
    "Gemini": "02-05T00:00",
    "Amazon": "02-01T00:00",
    "Salesforce": "01-15T00:00",
    "Coca Cola": "01-27T00:00",
    "Verizon/Visible": "01-05T00:00",
    "Crypto.com": "02-06T00:00",
    "X / xAI": "02-05T00:00",
    "Toyota": "02-06T00:00",
    "OpenAI": "02-04T00:00",
}


def capture(name: str) -> None:
    import requests
    import time

    m = markets(2026)[name]
    out = Path(m["id"] + ".json")
    if out.exists():
        return
    params = dict(condition=m["conditionId"], limit=50, side="BUY", taker_only="true")
    rows = []
    seen = set()
    with requests.Session() as client:
        client.trust_env = False
        for page in range(180):
            for attempt in range(4):
                time.sleep(0.42 + attempt * 2)
                try:
                    r = client.get(
                        "https://data-api.polymarket.com/v2/trades",
                        params=params,
                        timeout=(6, 12),
                    )
                    r.raise_for_status()
                    break
                except requests.RequestException as e:
                    if attempt == 3:
                        print(name, str(e)[:90])
                        return
            a = r.json()
            assert len(a["data"]) <= 50
            rows.extend(clean(x, m) for x in a["data"])
            cursor = a["pagination"]["next_cursor"]
            assert bool(cursor) == a["pagination"]["has_more"] and cursor not in seen
            if not cursor or rows[-1][0] < sec(cases[name]):
                break
            params["cursor"] = cursor
            seen.add(cursor)
    assert all(x[0] >= y[0] for x, y in zip(rows, rows[1:]))
    print(name, len(rows), iso(rows[-1][0]) if rows else None, page + 1, flush=True)
    with out.open("x") as f:
        json.dump(
            dict(
                name=name,
                through=iso(sec(cases[name])),
                pages=page + 1,
                exhausted=not cursor,
                rows=rows,
            ),
            f,
        )


def book(name: str) -> None:
    import requests

    m = markets(2027)[name]
    path = Path("book" + m["id"] + ".json")
    if path.exists():
        return
    token = json.loads(m["clobTokenIds"])[0]
    r = requests.get(
        "https://clob.polymarket.com/book", params={"token_id": token}, timeout=12
    )
    r.raise_for_status()
    b = r.json()
    assert (
        b["market"] == m["conditionId"]
        and b["asset_id"] == token
        and json.loads(m["outcomes"])[0] == "Yes"
    )
    for field in ["asks", "bids"]:
        assert len(b[field]) <= 1000 and all(
            0 < float(v["price"]) < 1 and float(v["size"]) > 0 for v in b[field]
        )
    with path.open("x") as f:
        json.dump(
            dict(
                received=datetime.now(UTC).isoformat(),
                date=r.headers.get("Date"),
                book=b,
            ),
            f,
        )


if __name__ == "__main__":
    import sys
    from concurrent.futures import ThreadPoolExecutor

    if "fetch" in sys.argv:
        with ThreadPoolExecutor(3) as pool:
            list(pool.map(book, markets(2027)))
            list(pool.map(capture, cases))
