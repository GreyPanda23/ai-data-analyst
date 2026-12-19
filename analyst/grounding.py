"""Check that every number in AI-written text really comes from the computed results."""

import math
import re
from collections.abc import Iterable

NUMBER = re.compile(r"(?<![\w.])([-−+]?)(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?\s?(%|(?:thousand|million|billion|lakh|crore|[KMB]|bn|mn)\b)?",
                    re.IGNORECASE)
SCALE = {"k": 1e3, "thousand": 1e3, "m": 1e6, "mn": 1e6, "million": 1e6, "b": 1e9, "bn": 1e9, "billion": 1e9,
         "lakh": 1e5, "crore": 1e7}


def numbers_in(text: str) -> list[tuple[str, float, float]]:
    """(as written, value, how far off rounding may make it) for each number in the text."""
    found = []
    for m in NUMBER.finditer(text):
        _, whole, decimals, suffix = m.groups()
        scale = SCALE.get((suffix or "").lower(), 1)
        value = float(whole.replace(",", "") + (decimals or "")) * scale
        step = scale * 10 ** -(len(decimals) - 1 if decimals else 0)
        found.append((m.group().strip(), value, step / 2))
    return found


def known_values(*sources: object) -> set[float]:
    """Every number in the given values: numbers themselves, and numbers inside text and dates."""
    known: set[float] = set()
    for source in sources:
        if isinstance(source, bool) or source is None:
            continue
        if isinstance(source, (int, float)):
            if not math.isnan(source):
                known.add(abs(float(source)))
        elif isinstance(source, dict):
            known |= known_values(*source.keys(), *source.values())
        elif isinstance(source, Iterable) and not isinstance(source, str):
            known |= known_values(*source)
        else:
            known |= {value for _, value, _ in numbers_in(str(source))}
            known |= {float(d) for d in re.findall(r"\d+", str(source))}   # 2025-07-01 -> 2025, 7, 1
    return known


def unsupported_numbers(text: str, *sources: object) -> list[str]:
    """Numbers in the text that match nothing in the sources, allowing for rounding and for 0.26 = 26%.

    Signs are ignored ("fell by 5%" for -5). The check can't tell whether a number is attached to the
    right thing, so it catches made-up numbers, not mixed-up ones.
    """
    known = known_values(*sources)
    missing = []
    for written, value, tolerance in numbers_in(text):
        options = [value, value / 100] if written.endswith("%") else [value]
        margins = [tolerance, tolerance / 100]
        if not any(abs(k - v) <= margin * 1.0001 + 1e-9 for v, margin in zip(options, margins) for k in known):
            missing.append(written)
    return missing
