"""Report-style sheets. The layout copies a real financial model; all names and numbers are made up."""

import pytest
from openpyxl import Workbook

import config
from analyst.eda import analyse_report
from analyst.layout import PERIOD
from analyst.loader import load_table
from analyst.quality import check_quality

PL = [
    ["ACME — P&L Summary"], ["Seed stage | all figures in USD"],
    ["Line Item", "FY2026 (Y1)", "FY2027 (Y2)", "FY2028 (Y3)", "Notes"],
    ["💰  REVENUE"],
    ["  Subscriptions (USD)", 0, 500, 900, None],
    ["  Services (USD)", 100, 100, 100, "Flat"],
    ["TOTAL REVENUE (USD)", 100, 600, 1000, "Sum"],
    ["COSTS  (verified)"],
    ["  Salaries", 300, 320, 350],
    ["  Hosting", 20, 30, 50],
    ["TOTAL COSTS (USD)", 320, 350, 400],
    ["RESULT"],
    ["EBITDA (USD)", -220, 250, 600],
    ["EBITDA Margin %", -2.2, 0.4167, 0.6],
]


def check(tmp_path, rows):
    book = Workbook()
    for row in rows:
        book.active.append(row)
    book.save(tmp_path / "m.xlsx")
    return check_quality(load_table(tmp_path / "m.xlsx"))


def changed(row, column, value):
    rows = [list(r) for r in PL]
    rows[row - 1][column] = value
    return rows


@pytest.mark.parametrize("text", ["2025", "FY2026 (Y1)", "FY26", "Q1", "Q3 2025", "2025 Q3", "Jan", "Jan-25", "March 2025",
                                  "2025-03", "Year 1", "Y2", "2024/25", "H1 2025", "2025E"])
def test_period_headers(text):
    assert PERIOD.fullmatch(text)


@pytest.mark.parametrize("text", ["Quantity", "Market", "Mayor", "Notes", "12345", "Q5", "Order 2025", "Decision"])
def test_not_periods(text):
    assert not PERIOD.fullmatch(text)


def test_headings_and_indents_are_not_problems(tmp_path):
    report = check(tmp_path, PL)
    assert report.layout == "statement" and report.issues == []
    assert report.statement.total_of == {7: [5, 6], 11: [9, 10]}
    assert report.statement.lines.loc[5, ["section", "item"]].tolist() == ["Revenue", "Subscriptions (USD)"]


def test_a_wrong_total_is_found(tmp_path):
    report = check(tmp_path, changed(11, 3, 450))
    assert [(i.check, i.column, i.rows) for i in report.issues] == [("wrong_total", "FY2028 (Y3)", [11])]


def test_errors_text_and_gaps_are_found(tmp_path):
    rows = changed(13, 2, "#REF!")
    rows[8][1], rows[9][3] = "300", None
    found = {i.check: i.rows for i in check(tmp_path, rows).issues}
    assert found["excel_error"] == [13] and found["number_as_text"] == [9] and found["gap"] == [10]


def test_findings(tmp_path):
    analysis, cleaned = analyse_report(check(tmp_path, PL))
    titles = [f.title for f in analysis.findings]
    assert cleaned is None and analysis.unit == "USD"
    assert "TOTAL REVENUE (USD) grows to 10.0 times its starting level between FY2026 (Y1) and FY2028 (Y3)" in titles
    assert "EBITDA (USD) turns positive in FY2027 (Y2)" in titles
    assert "Subscriptions (USD) makes up 90% of TOTAL REVENUE (USD) in FY2028 (Y3)" in titles


def test_periods_that_start_below_a_block_of_text(tmp_path):
    rows = [["Company", "Acme"], ["Product", "A very long description of the product"], [],
            ["SNAPSHOT", "2026", "2027", "2028"], ["Revenue", 1, 2, 3], ["Users", 10, 20, 30],
            ["Risks"], ["Churn", "Risk: LOW", "Watch it", None]]
    report = check(tmp_path, rows)
    assert report.layout == "statement"
    assert report.statement.lines["item"].tolist() == ["Revenue", "Users"]
    assert report.statement.skipped_text_rows == 1


def test_text_pages_are_recognised(tmp_path):
    rows = [["Topic", "Explanation"]] + [[f"Topic {c}", f"A long sentence that explains {c} to the reader."] for c in "ABCDE"]
    report = check(tmp_path, rows)
    assert report.layout == "text" and report.issues == []
    assert analyse_report(report) == (None, None)


def test_raw_data_is_still_raw_data():
    assert check_quality(load_table(config.SAMPLES_DIR / "sales_orders.csv")).layout == "records"
