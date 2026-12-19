"""The answer key must match the file, or every later phase is tested against wrong answers."""

import json

import numpy as np
import pandas as pd
import pytest

import config
from scripts import make_sample_data as maker


@pytest.fixture(scope="module")
def raw():
    # Everything as text, exactly as written in the file
    return pd.read_csv(config.SAMPLES_DIR / "sales_orders.csv", dtype=str, keep_default_na=False)


@pytest.fixture(scope="module")
def key():
    return json.loads((config.SAMPLES_DIR / "answer_key.json").read_text())


@pytest.fixture(scope="module")
def clean():
    return maker.make_clean(np.random.default_rng(maker.SEED))


def ids(rows: pd.DataFrame) -> list[str]:
    return sorted(rows["order_id"])


def test_row_count_and_ids(raw, key):
    assert len(raw) == key["rows_in_file"] == maker.N_ORDERS + 12 + 3
    assert raw["order_id"].nunique() == maker.N_ORDERS


def test_problems_never_share_a_row(key):
    planted = [i for issue in key["issues"].values() for i in issue["order_ids"]]
    assert len(planted) == len(set(planted)) == sum(i["count"] for i in key["issues"].values())


def test_planted_problems_are_exactly_the_ones_in_the_file(raw, key):
    price = pd.to_numeric(raw["unit_price"], errors="coerce")
    units, discount = raw["units"].astype(float), raw["discount_pct"].astype(float)
    expected = units * price * (1 - discount / 100)
    full_copy = raw.duplicated()
    found = {
        "missing_customer": raw["customer"] == "",
        "missing_rating": raw["rating"] == "",
        "placeholder_sales_rep": raw["sales_rep"].isin(["N/A", "-", "unknown"]),
        "region_spelling": ~raw["region"].isin(maker.REGIONS),
        "date_day_first": raw["order_date"].str.contains("/"),
        "date_text_month": raw["order_date"].str.contains("[A-Z]"),
        "date_impossible": raw["order_date"] == "2025-02-30",
        "date_future": raw["order_date"].str.startswith("2052"),
        "price_as_text": raw["unit_price"].str.startswith("AED"),
        "price_typo": price > 5000,
        "negative_units": units < 0,
        "discount_over_100": discount > 100,
        "duplicate_rows": full_copy,
        "duplicate_order_id": raw.duplicated("order_id") & ~full_copy,
    }
    for name, mask in found.items():
        assert ids(raw[mask]) == key["issues"][name]["order_ids"], name

    # Price typos, negative units and bad discounts break the revenue formula too; what's left is the real mismatch
    other = found["price_typo"] | found["negative_units"] | found["discount_over_100"] | price.isna()
    mismatch = (expected - raw["revenue"].astype(float)).abs() > 0.02
    assert ids(raw[mismatch & ~other]) == key["issues"]["revenue_mismatch"]["order_ids"]


def test_patterns_are_really_in_the_data(clean):
    year, quarter = clean["order_date"].dt.year, clean["order_date"].dt.quarter
    revenue = clean.groupby(year)["revenue"].sum()
    assert revenue[2025] > revenue[2024] * 1.1
    for y in (2024, 2025):
        assert clean[year == y].groupby(quarter)["order_id"].count().idxmax() == 4
    oman = clean[(clean["region"] == "Oman") & (year == 2025)]
    assert (oman["order_date"].dt.month >= 7).sum() < (oman["order_date"].dt.month < 7).sum() * 0.6
    relative_units = clean["units"] / clean.groupby("product")["units"].transform("median")
    assert relative_units.corr(clean["discount_pct"]) > 0.4
    delivery = clean.groupby("region")["delivery_days"].mean()
    assert 3 < delivery["KSA"] - delivery["UAE"] < 5
    assert clean["delivery_days"].corr(clean["rating"]) < -0.6


def test_clean_facts_match(clean, key):
    assert maker.clean_facts(clean) == key["clean_facts"]
