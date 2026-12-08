"""Decode JSON published in AIHOT's public React Router documents."""
from __future__ import annotations

import json
import re


def published_route_data(raw: str | bytes, route_name: str, key: str, *fields: str):
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    stream = re.search(r'window\.__reactRouterContext\.streamController\.enqueue\(("(?:[^"\\]|\\.)*")\)', raw)
    if not stream:
        raise ValueError("AIHOT document has no published route data")
    values = json.loads(json.loads(stream[1]))
    if not isinstance(values, list) or not values:
        raise ValueError("AIHOT route data must be a nonempty list")

    def entries(index):
        if type(index) is not int or not 0 <= index < len(values) or not isinstance(values[index], dict):
            raise ValueError("invalid AIHOT route object reference")
        for encoded, ref in values[index].items():
            if not re.fullmatch(r"_\d+", encoded):
                raise ValueError("invalid AIHOT route data key")
            location = int(encoded[1:])
            if location >= len(values) or not isinstance(values[location], str):
                raise ValueError("invalid AIHOT route data key reference")
            yield values[location], ref

    def reference(index, name):
        for field, ref in entries(index):
            if field == name:
                return ref
        raise ValueError("missing AIHOT route data")

    budget = len(values) * 12

    def expand(index, depth=0):
        nonlocal budget
        budget -= 1
        if depth > 40 or budget < 0:
            raise ValueError("AIHOT route data exceeds decode limits")
        if index == -5:
            return None
        if type(index) is not int or not 0 <= index < len(values):
            raise ValueError("invalid AIHOT route data reference")
        value = values[index]
        if isinstance(value, dict):
            return {field: expand(ref, depth + 1) for field, ref in entries(index)}
        if isinstance(value, list):
            return [expand(ref, depth + 1) for ref in value]
        return value

    loader = reference(0, "loaderData")
    index = reference(reference(loader, route_name), key)
    for field in fields:
        index = reference(index, field)
    return expand(index)
