"""Turn text into numbers and dates, and remember how each value was written."""

import re
from datetime import date, datetime

import numpy as np
import pandas as pd

PLAIN_NUMBER = re.compile(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?")
# Named currencies only: "any three letters" would turn codes like ORD-001 or SKU123 into numbers
_CODES = "AED|SAR|QAR|OMR|KWD|BHD|USD|EUR|GBP|INR|JPY|CNY|CHF|CAD|AUD|SGD|EGP|PKR"
CURRENCY = re.compile(rf"^(?:{_CODES}|Rs\.?|[$€£¥₹])\s*|\s*(?:{_CODES}|[$€£¥₹%])$")


def parse_number(text: str) -> float:
    """'AED 1,600.00' -> 1600.0, '(250)' -> -250.0, '12,5' -> 12.5. NaN if it isn't a number."""
    text = text.strip()
    negative = text.startswith("(") and text.endswith(")")   # accounting style
    text = text[1:-1].strip() if negative else text
    sign = "-" if text.startswith("-") else ""
    text = CURRENCY.sub("", text.removeprefix("-").strip()).strip()
    if re.fullmatch(r"-?\d{1,3}(,\d{3})+(\.\d+)?", text):
        text = text.replace(",", "")                          # 1,600.00
    elif re.fullmatch(r"-?(\d{1,3}(\.\d{3})+|\d+),\d+", text):
        text = text.replace(".", "").replace(",", ".")        # 1.600,00 (European)
    if not PLAIN_NUMBER.fullmatch(text):
        return np.nan
    value = float(sign + text) if not (sign and text.startswith("-")) else np.nan
    return -value if negative else value


def to_numbers(values: pd.Series, typed: bool) -> tuple[pd.Series, pd.Series]:
    """(numbers, was_text): was_text marks numbers that needed cleaning up before they could be read.

    In Excel even a plain '450' counts when it's stored as text, because Excel won't add it up.
    """
    is_text = values.map(lambda v: isinstance(v, str))
    # Only real numbers and plainly written ones; True/False and dates are not numbers here
    plain = values.map(lambda v: (isinstance(v, (int, float)) and not isinstance(v, bool))
                       or (isinstance(v, str) and PLAIN_NUMBER.fullmatch(v.strip()) is not None))
    numbers = pd.to_numeric(values.where(plain), errors="coerce").astype(float)
    odd = is_text & ~plain
    if odd.any():
        numbers[odd] = values[odd].map(parse_number).astype(float)
    return numbers, numbers.notna() & is_text & (odd | typed)


# --- Dates --------------------------------------------------------------------

MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), start=1)}
TIME = r"(?:[T ]\d{1,2}:\d{2}.*)?"
YMD = re.compile(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})" + TIME)
NUMERIC = re.compile(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})" + TIME)
DAY_MONTH_NAME = re.compile(r"(\d{1,2})[ -]([A-Za-z]{3,9})\.?,?[ -](\d{4}|\d{2})")
MONTH_NAME_DAY = re.compile(r"([A-Za-z]{3,9})\.? (\d{1,2}),? (\d{4})")


def _build(year, month, day) -> pd.Timestamp:
    year = int(year) + (2000 if int(year) < 70 else 1900 if int(year) < 100 else 0)
    try:
        return pd.Timestamp(datetime(year, int(month), int(day)))
    except ValueError:
        return pd.NaT   # looks like a date but doesn't exist, e.g. 30 February


def day_first(texts: pd.Series) -> bool | None:
    """Is 03/04/2025 the 3rd of April? Decided by values like 25/04/2025. None = no evidence, or it conflicts."""
    parts = texts.dropna().astype(str).str.extract(r"^(\d{1,2})[-/.](\d{1,2})[-/.]\d").dropna().astype(int)
    day, month = (parts[0] > 12).any(), (parts[1] > 12).any()
    return None if day == month else bool(day)


def to_dates(values: pd.Series) -> tuple[pd.Series, pd.Series]:
    """(dates, styles). Style is how the value was written, or None if it doesn't look like a date.

    A value with a style but no date (NaT) is written like a date that doesn't exist.
    """
    month_first = day_first(values) is False

    def read(value):
        if isinstance(value, (datetime, date)):
            return pd.Timestamp(value), "Excel date"
        if not isinstance(value, str):
            return pd.NaT, None
        text = value.strip()
        if m := YMD.fullmatch(text):
            return _build(*m.groups()), "YYYY-MM-DD"
        if m := NUMERIC.fullmatch(text):
            first, second, year = m.groups()
            return (_build(year, first, second), "MM/DD/YYYY") if month_first else (_build(year, second, first), "DD/MM/YYYY")
        if m := DAY_MONTH_NAME.fullmatch(text):
            day, month, year = m.groups()
        elif m := MONTH_NAME_DAY.fullmatch(text):
            month, day, year = m.groups()
        else:
            return pd.NaT, None
        number = MONTHS.get(month[:3].lower())
        return (_build(year, number, day), "14 Mar 2024") if number else (pd.NaT, None)

    known = {v: read(v) for v in values.dropna().unique()}
    missing = (pd.NaT, None)
    pairs = [known[v] if v in known else missing for v in values]
    dates = pd.Series(pd.to_datetime([p[0] for p in pairs]), index=values.index)
    return dates, pd.Series([p[1] for p in pairs], index=values.index, dtype=object)
