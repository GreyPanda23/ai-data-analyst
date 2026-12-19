import json

import numpy as np
import pandas as pd
import pytest

import config
from analyst.charts import build_charts
from analyst.clean import clean
from analyst.eda import analyse, analyse_report
from analyst.html_report import write_html
from analyst.loader import Table, load_table
from analyst.quality import check_quality
from scripts.evaluate_analysis import PATTERNS, planted, shuffled


@pytest.fixture(scope="module")
def sales():
    table = load_table(config.SAMPLES_DIR / "sales_orders.csv")
    report = check_quality(table)
    return table, report, *analyse_report(report)


@pytest.fixture(scope="module")
def key():
    return json.loads((config.SAMPLES_DIR / "answer_key.json").read_text())


def explore(**columns):
    df = pd.DataFrame({k: pd.Series(v, dtype=object) for k, v in columns.items()})
    return analyse(clean(check_quality(Table(df, "t.csv", typed=True))))


# --- Cleaning ---

def test_cleaning_fixes_what_is_safe(sales):
    df = sales[3].df
    assert len(df) == 1203                                              # 12 copies removed, 3 reused IDs kept
    assert set(df["region"]) == {"UAE", "KSA", "Oman", "Qatar"}
    assert df["order_date"].isna().sum() == 4                           # 2 impossible + 2 in the future
    assert df["unit_price"].max() == 1600 and df["units"].min() > 0


def test_every_change_is_logged_and_the_original_is_untouched(sales):
    table, report, _, cleaned = sales
    assert {c.action for c in cleaned.changes} == {"fixed", "left out", "kept"}
    assert len(cleaned.changes) == len([i for i in report.issues if i.severity != "info" and i.check != "missing"])
    assert len(table.df) == 1215 and "U.A.E." in set(table.df["region"])


def test_the_real_outlier_is_kept(sales, key):
    df = sales[3].df
    assert df.loc[df["order_id"] == key["genuine_outlier"]["order_id"], "units"].tolist() == [900]


def test_totals_are_close_to_the_truth(sales, key):
    """Not exact: 8 wrong revenues and 3 reused IDs need a person to decide, so they're still in."""
    total = sales[3].df["revenue"].sum()
    assert total == pytest.approx(key["clean_facts"]["total_revenue"], rel=0.01)


# --- Patterns ---

def test_finds_the_planted_patterns(sales):
    findings = sales[2].findings
    assert [name for name, test in PATTERNS.items() if not any(test(f) for f in findings)] == []
    assert sales[2].measure == "revenue" and sales[2].unit == "AED"


def test_does_not_invent_patterns():
    assert [title for seed in range(5) for title in shuffled(seed)] == []
    assert planted(1)[1] == []


def test_calculated_columns_are_not_reported_as_discoveries(sales):
    pairs = [set(f.facts["columns"]) for f in sales[2].findings if f.kind == "relationship"]
    assert {"revenue", "units"} not in pairs


def test_steady_growth_is_not_a_season():
    days = [d for i, m in enumerate(pd.period_range("2022-01", "2024-12", freq="M"))
            for d in pd.date_range(m.start_time, m.end_time.normalize(), periods=20 + 2 * i).normalize()]
    analysis = explore(day=days, amount=np.random.default_rng(0).integers(10, 99, len(days)).tolist())
    assert [f.kind for f in analysis.findings if f.kind in ("season", "growth")] == ["growth"]


def test_short_history_makes_no_growth_claim():
    days = pd.date_range("2025-01-01", "2025-09-30").tolist()
    assert not [f for f in explore(day=days, amount=list(range(1, len(days) + 1))).findings if f.kind == "growth"]


def test_tables_without_dates_or_numbers():
    assert explore(team=["A", "B"] * 10, city=["X", "Y", "Z", "X"] * 5).findings == []
    assert explore(name=["only"]).findings == []


def test_choosing_the_measure(sales):
    assert analyse(sales[3], "units").measure == "units"
    with pytest.raises(ValueError, match="Choose from: units"):
        analyse(sales[3], "region")


def test_random_noise_around_zero_has_no_outliers():
    noise = np.random.default_rng(3).normal(size=500).round(3)
    assert explore(a=noise.tolist()).findings == []
    assert [f.facts["rows"] for f in explore(a=[*noise.tolist(), 40.0]).findings] == [[500]]


# --- Charts and report ---

def test_charts_show_the_same_numbers_as_the_data(sales):
    _, report, analysis, cleaned = sales
    charts = {c.title: c for c in build_charts(report, analysis, cleaned)}
    by_region = charts["revenue (AED) by region"].table.set_index("region")["revenue"]
    assert by_region["UAE"] == pytest.approx(cleaned.df.loc[cleaned.df["region"] == "UAE", "revenue"].sum())
    assert "Oman: rows per month" in charts and len(charts) >= 8


def test_charts_for_a_very_small_table():
    df = pd.DataFrame({"a": list(range(40)), "b": list(range(40)), "c": ["x"] * 40}, dtype=object)
    report = check_quality(Table(df, "t.csv", typed=True))
    analysis, cleaned = analyse_report(report)
    charts = build_charts(report, analysis, cleaned)
    assert charts and all(len(c.table) >= 2 for c in charts)


@pytest.mark.parametrize("name", ["sales_orders.csv", "targets_2025.xlsx"])
def test_html_report(tmp_path, name):
    table = load_table(config.SAMPLES_DIR / name)
    report = check_quality(table)
    analysis, cleaned = analyse_report(report)
    html = write_html(table, report, analysis, cleaned, build_charts(report, analysis, cleaned), tmp_path / "r.html").read_text()
    assert html.count("Plotly.newPlot(") >= 1 and "Findings" in html
    assert "<script src=" not in html     # works offline


def test_html_from_the_data_is_escaped(tmp_path):
    df = pd.DataFrame({"name": ["<script>alert(1)</script>"] * 20 + ["b"] * 20, "amount": list(range(1, 41))}, dtype=object)
    table = Table(df, "<b>.csv", typed=True)
    report = check_quality(table)
    analysis, cleaned = analyse_report(report)
    html = write_html(table, report, analysis, cleaned, build_charts(report, analysis, cleaned), tmp_path / "r.html").read_text()
    assert "<script>alert(1)" not in html and "<b>.csv" not in html
