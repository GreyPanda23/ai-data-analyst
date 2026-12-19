import math
from datetime import datetime

import pandas as pd
import pytest

from analyst.parsing import parse_number, to_dates, to_numbers


@pytest.mark.parametrize("text, expected", [
    ("AED 1,600.00", 1600), ("$1,200", 1200), ("-$50", -50), ("$-50", -50), ("(250)", -250), ("12%", 12),
    ("1.600,50", 1600.5), ("12,5", 12.5), ("1,234", 1234), ("450 SAR", 450), ("1e3", 1000),
])
def test_parse_number(text, expected):
    assert parse_number(text) == expected


@pytest.mark.parametrize("text", ["ORD-001", "SKU123", "12 boxes", "1,23,4", "--5", "", "2025-01-01"])
def test_not_numbers(text):
    assert math.isnan(parse_number(text))


def test_plain_text_numbers_are_only_odd_in_excel():
    values = pd.Series(["450", "AED 1"], dtype=object)
    assert to_numbers(values, typed=False)[1].tolist() == [False, True]
    assert to_numbers(values, typed=True)[1].tolist() == [True, True]


def test_dates_in_many_styles():
    dates, styles = to_dates(pd.Series(["2024-03-14", "14/03/2024", "14 Mar 2024", "March 14, 2024",
                                        datetime(2024, 3, 14), "2025-02-30", "soon", None], dtype=object))
    assert (dates[:5] == pd.Timestamp("2024-03-14")).all()
    assert pd.isna(dates[5]) and styles[5] == "YYYY-MM-DD"    # written like a date, but impossible
    assert styles[6] is None


def test_day_and_month_order_is_decided_by_the_whole_column():
    assert to_dates(pd.Series(["03/04/2025", "25/04/2025"]))[0][0] == pd.Timestamp("2025-04-03")
    assert to_dates(pd.Series(["03/04/2025", "04/25/2025"]))[0][0] == pd.Timestamp("2025-03-04")
