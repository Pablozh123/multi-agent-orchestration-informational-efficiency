"""Secondary rules, keep one opportunity per contract or shared expiry."""

from operations.analysis.updown_confirmed import (
    confirmed_books,
    ordered_strikes,
    simulate,
)
from operations.analysis.updown_ten import N, inspect_case


def first_ordered(tape: dict, markets: dict, seen: set) -> list[dict]:
    """Reject an uncovered price interval before considering the first quote."""
    unique = [m for k, m in markets.items() if k == m["up"] and m["strike"] is not None]
    possible = []
    for p in sorted(unique, key=lambda m: -m["start"]):
        if p["venue"] != "pm":
            continue
        for d in unique:
            if (
                d["venue"] != "limitless"
                or p["source"] != d["source"]
                or p["end"] != d["end"]
            ):
                continue
            if p["start"] == d["start"]:
                if p["slug"] != d["external_slug"]:
                    continue
                key = ("same", p["slug"])
            else:
                key = ("cross", p["end"])
            if key not in seen:
                for side in ("up", "down"):
                    if ordered_strikes(p, d, side):
                        possible.append((key, p, d, side))
    cases = []
    for t in sorted(tape):
        for key, p, d, side in possible:
            if key in seen or not confirmed_books(tape, t, p, d, side, N):
                continue
            seen.add(key)
            signal = simulate(tape, t, p, d, side, N)
            cases.append(
                dict(
                    inspect_case(signal, tape, p, d),
                    variant=key[0],
                    lm_market=d["external_slug"],
                    pm_strike=p["strike"],
                    lm_strike=d["strike_text"],
                )
            )
    return cases
