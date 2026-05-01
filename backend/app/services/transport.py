from __future__ import annotations

import re
from typing import Any


def compact_transport_options(options: list[dict[str, Any]], *, fallback_name: str) -> list[dict[str, str]]:
    compacted: list[dict[str, str]] = []
    for index, item in enumerate(options):
        if not isinstance(item, dict):
            continue
        name = str(
            item.get("name")
            or item.get("airline_or_platform")
            or item.get("operator")
            or item.get("title")
            or f"{fallback_name} {index + 1}"
        ).strip()
        timings = str(item.get("timings") or item.get("time") or item.get("duration") or "check site").strip()
        price = str(item.get("price") or item.get("price_estimate") or item.get("fare") or "check site").strip()
        compacted.append({"name": name, "timings": timings, "price": price})
    return compacted or [{"name": fallback_name, "timings": "check site", "price": "check site"}]


def price_value(option: dict[str, str]) -> int | None:
    digits = re.sub(r"[^0-9]", "", option.get("price", ""))
    return int(digits) if digits else None


def choose_optimal_option(
    flights: list[dict[str, str]],
    trains: list[dict[str, str]],
    cabs: list[dict[str, str]],
    preference: str = "",
) -> dict[str, str]:
    candidates: list[tuple[str, dict[str, str]]] = [
        *[("flight", item) for item in flights],
        *[("train", item) for item in trains],
        *[("cab", item) for item in cabs],
    ]
    pref = preference.lower()
    if "flight" in pref and flights:
        return {"mode": "flight", **flights[0]}
    if "train" in pref and trains:
        return {"mode": "train", **trains[0]}
    priced = [(mode, item, price_value(item)) for mode, item in candidates]
    priced = [(mode, item, price) for mode, item, price in priced if price is not None]
    if priced:
        mode, item, _ = min(priced, key=lambda row: row[2])
        return {"mode": mode, **item}
    if flights:
        return {"mode": "flight", **flights[0]}
    if trains:
        return {"mode": "train", **trains[0]}
    if cabs:
        return {"mode": "cab", **cabs[0]}
    return {"mode": "unknown", "name": "No live option found", "timings": "check site", "price": "check site"}
