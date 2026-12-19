"""Odd files must go through every step, or be refused with a clear message. Never a crash."""

import pytest
from openpyxl import Workbook

from analyst.charts import build_charts
from analyst.database import Database
from analyst.eda import analyse_report
from analyst.insights import readable, without_ai
from analyst.loader import LoadError, load_table
from analyst.quality import check_quality
from analyst.report import write_report


def rows(header, make, n=60):
    return header + "\n" + "\n".join(make(i) for i in range(n))


FILES = {
    "one row": "a,b\n1,2\n",
    "one column": rows("x", str),
    "an empty column": rows("a,b", lambda i: f"{i},"),
    "only text": rows("name,note", lambda i: f"n{i},hello {i}"),
    "nothing varies": rows("a,b", lambda i: "1,x"),
    "only negative": rows("id,loss", lambda i: f"{i},{-i - 1}"),
    "only zeros": rows("shop,sales", lambda i: f"{'AB'[i % 2]},0"),
    "Arabic and emoji": rows("المدينة,💰 sales,date", lambda i: f"{['دبي', 'الدوحة'][i % 2]},{i * 7 % 90 + 1},2025-01-{i % 28 + 1:02d}"),
    "line breaks in cells": rows("id,comment,v", lambda i: f'{i},"line 1\nline, ""2""",{i}'),
    "odd column names": rows('"a ""b""","x;y","$p%",row,file_row', lambda i: f"{i},t{i % 3},{i % 40},{i},{i}"),
    "names that differ in capitals": rows("Sales,sales,SALES", lambda i: f"{i},{i},x", 40),
    "all on one day": rows("date,v", lambda i: f"2025-01-01,{i}"),
    "dates over centuries": rows("date,v", lambda i: f"{1000 + i * 100}-01-01,{i}", 100),
    "huge numbers": rows("shop,v", lambda i: f"{'AB'[i % 2]},{10 ** (i % 30)}"),
    "infinity": rows("shop,v", lambda i: f"{'AB'[i % 2]},{['inf', 'NaN', '1e400', '5'][i % 4]}"),
    "null characters": "a,b\n1,\x00\n2,3\n",
    "a P&L of zeros": rows("Item,Jan,Feb,Mar", lambda i: f"{'Total' if i == 11 else f'L{i}'},0,0,0", 12),
    "a P&L with 30 years": "Item," + ",".join(map(str, range(2000, 2030))) + "\nIn" + ",5" * 30 + "\nOut" + ",-5" * 30 + "\nTotal costs" + ",0" * 30,
}


@pytest.mark.parametrize("name", FILES)
def test_goes_through_every_step(tmp_path, name):
    path = tmp_path / "f.csv"
    path.write_text(FILES[name], encoding="utf-8")
    table = load_table(path)
    report = check_quality(table)
    analysis, cleaned = analyse_report(report)
    if analysis is None:
        return      # recognised as a page of text
    db = Database.from_report(report, cleaned)
    assert db.describe() and len(db.query("SELECT * FROM data").table)
    story = without_ai(readable(analysis, report))
    assert write_report(table, report, analysis, cleaned, build_charts(report, analysis, cleaned), story, tmp_path / "r.docx").exists()


def test_empty_excel_sheet(tmp_path):
    Workbook().save(tmp_path / "e.xlsx")
    with pytest.raises(LoadError, match="empty"):
        load_table(tmp_path / "e.xlsx")
