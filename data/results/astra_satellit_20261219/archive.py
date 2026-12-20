"""Bounded public reads for the pre-specified study. No credentials, no live feeds."""

import hashlib
import json
import re
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

ROOT = Path(__file__).resolve().parent
OLD = ROOT.parent / "astra_20261218" / "inputs"
CACHE = ROOT / "archive"
PAC = ZoneInfo("America/Los_Angeles")
UTC = timezone.utc
DAYS = [date(2026, 10, 23) + timedelta(i) for i in range(55)]
CITIES = dict(LAX="los-angeles", SFO="san-francisco", SEA="seattle")
S3 = "https://noaa-goes18.s3.amazonaws.com/"
LOCK = threading.Lock()


def at(d: date, hour: int = 11, minute: int = 25) -> datetime:
    return datetime(d.year, d.month, d.day, hour, minute, tzinfo=PAC).astimezone(UTC)


def slug(s: str, d: date) -> str:
    return f"highest-temperature-in-{CITIES[s]}-on-{d:%B}-{d.day}-2026".lower()


def get(name: str, url: str, **params) -> bytes:
    if not re.fullmatch(r"[\w.-]+", name) or not url.startswith("https://"):
        raise ValueError(name)
    p = CACHE / name
    if p.exists():
        return p.read_bytes()
    with requests.Session() as session:
        session.trust_env = False
        for attempt in range(3):
            r = session.get(url, params=params, timeout=45, allow_redirects=False)
            if r.status_code not in (429, 500, 502, 503, 504):
                break
            time.sleep(4 * (attempt + 1))
        r.raise_for_status()
        if r.status_code != 200 or not 1 < len(r.content) < 13000000:
            raise ValueError((name, r.status_code))
        if name.endswith(".nc") and not r.content.startswith(b"\x89HDF"):
            raise ValueError(name)
        if name.endswith(".json"):
            json.loads(r.content)
        if name.endswith(".csv") and not r.content.startswith(b"station,valid,"):
            raise ValueError(name)
        if name.endswith(".xml"):
            ET.fromstring(r.content)
        with LOCK:
            with p.open("xb") as f:
                f.write(r.content)
            with (ROOT / "sources.jsonl").open("a", encoding="utf8") as f:
                print(
                    json.dumps(
                        [
                            name,
                            r.url,
                            datetime.now(UTC).isoformat(),
                            hashlib.sha256(r.content).hexdigest(),
                        ]
                    ),
                    file=f,
                )
        return r.content


def scene(d: date, minute: int, online: bool = False) -> tuple:
    stamp = at(d) - timedelta(minutes=25 - minute)
    prefix = stamp.strftime("ABI-L2-ACMC/%Y/%j/%H/OR_ABI-L2-ACMC-M6_G18_s%Y%j%H%M")
    name = f"{d}_{minute}"
    xml = OLD / f"{d}.xml" if minute == 11 else CACHE / f"{name}.xml"
    if not xml.exists() and online:
        get(name + ".xml", S3, prefix=prefix, **{"max-keys": 3})
    (obj,) = [
        o
        for o in ET.parse(xml).findall("{*}Contents")
        if o.findtext("{*}Key").startswith(prefix)
    ]
    key = obj.findtext("{*}Key")
    if not re.fullmatch(re.escape(prefix) + r"\d{3}_e\d{14}_c\d{14}\.nc", key):
        raise ValueError(key)
    modified = datetime.fromisoformat(obj.findtext("{*}LastModified"))
    path = OLD / f"{d}.nc" if minute == 11 else CACHE / f"{name}.nc"
    if online and minute != 11:
        get(path.name, S3 + key)
    # Keep the discrepant local copy untouched. Use only the independently verified S3 copy.
    checked = CACHE / ("verified_" + path.name)
    if checked.exists():
        path = checked
    if hashlib.md5(path.read_bytes()).hexdigest() != obj.findtext("{*}ETag").strip('"'):
        raise ValueError("Unexpected S3 ETag: " + path.name)
    return path, key, modified, int(obj.findtext("{*}Size"))


def event(s: str, d: date) -> dict:
    p = OLD / f"{d}.json" if s == "LAX" else CACHE / f"{s}_{d}.json"
    e = json.loads(p.read_bytes())
    assert e["slug"] == slug(s, d) and 1 < len(e["markets"]) <= 50
    return e


def base(d: date) -> None:
    for s in ("SEA", "SFO"):
        try:
            get(
                f"{s}_{d}.json",
                "https://gamma-api.polymarket.com/events/slug/" + slug(s, d),
            )
        except Exception as err:
            print(d, s, str(err)[:140], flush=True)
    for minute in (-9, 1):
        try:
            scene(d, minute, True)
        except Exception as err:
            print(d, minute, str(err)[:140], flush=True)


def awc(d: date) -> None:
    for s in CITIES:
        try:
            get(
                f"awc_{s}_{d}.json",
                "https://aviationweather.gov/api/data/metar",
                ids="K" + s,
                format="json",
                date=at(d, 23, 59).strftime("%Y-%m-%dT%H:%M:%SZ"),
                hours=24,
            )
        except Exception as err:
            print("AWC", s, d, str(err)[:100], flush=True)
        time.sleep(1.2)


def iem() -> None:
    for s in ("SEA", "SFO"):
        get(
            s + ".csv",
            "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py",
            station=s,
            data=["sknt", "drct", "skyc1", "metar"],
            year1=2026,
            month1=10,
            day1=23,
            year2=2026,
            month2=12,
            day2=17,
            tz="America/Los_Angeles",
            format="onlycomma",
            latlon="no",
            elev="no",
            report_type=[1, 3],
        )
        time.sleep(2)


def manifest(d: date) -> dict:
    return json.loads(
        get(
            f"{d}.manifest.json",
            f"https://dl.pendulumflow.com/v3.1/{d}/19/{d}T19.manifest.json",
        )
    )


if __name__ == "__main__":
    CACHE.mkdir(exist_ok=True)
    with ThreadPoolExecutor(4) as pool:
        tasks = [
            pool.submit(iem),
            pool.submit(manifest, DAYS[-1]),
            pool.submit(awc, DAYS[-1]),
        ]
        tasks.extend(pool.submit(base, d) for d in DAYS)
        for task in tasks:
            if task.exception():
                print(str(task.exception())[:160], flush=True)
        sample = CACHE / f"awc_SFO_{DAYS[-1]}.json"
        if sample.exists() and json.loads(sample.read_bytes()):
            for d in reversed(DAYS[:-1]):
                if d >= date(2026, 11, 21):
                    awc(d)
    print(len(list(CACHE.iterdir())), flush=True)
