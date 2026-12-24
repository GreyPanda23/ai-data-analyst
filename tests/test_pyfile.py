"""Tables typed into a .py file are read without running the file."""
from datetime import datetime

import pytest

from analyst.loader import LoadError, load_table, sheet_names
from analyst.quality import check_quality

SHOP = '''import pandas as pd
from datetime import date

orders = [
    {"order_id": "A-1", "day": date(2025, 1, 3), "region": "UAE", "units": 4, "revenue": 400.0},
    {"order_id": "A-2", "day": date(2025, 1, 4), "region": "uae", "units": 2, "revenue": 200.0},
    {"order_id": "A-3", "day": date(2025, 2, 30), "region": "KSA", "units": 1, "revenue": None},
]
targets = {"region": ["UAE", "KSA", "Oman"], "target": [1000, -800, 300]}
df = pd.DataFrame(targets)
grid = pd.DataFrame([["Pen", 2.5], ["Book", 12]], columns=["product", "price"])
headed = [["product", "price"], ["Pen", 2.5], ["Bag", "AED 40"]]
loaded = pd.read_csv("elsewhere.csv")
'''


def write(tmp_path, text, name="data.py"):
    path = tmp_path / name
    path.write_text(text)
    return path


def test_every_typed_table_is_found(tmp_path):
    path = write(tmp_path, SHOP)
    assert sheet_names(path) == ["orders", "df", "grid", "headed"]   # targets shows up once, as df
    orders = load_table(path)
    assert orders.sheet == "orders" and list(orders.df.index) == [5, 6, 7]   # line numbers in the file
    assert orders.df.loc[5, "day"] == datetime(2025, 1, 3) and orders.df.loc[7, "revenue"] is None
    assert any("without running it" in n for n in orders.notes) and any("loaded" in n for n in orders.notes)
    assert list(load_table(path, "grid").df.columns) == ["product", "price"]
    assert load_table(path, "headed").df.loc[2, "price"] == "AED 40"
    assert list(load_table(path, "df").df["target"]) == [1000, -800, 300]


def test_problems_in_a_python_table_are_reported(tmp_path):
    found = {(i.check, i.column): i.rows for i in check_quality(load_table(write(tmp_path, SHOP))).issues}
    assert found[("impossible_date", "day")] == [7] and found[("spelling", "region")] == [6]


@pytest.mark.parametrize("code", [
    'import os\nos.system("touch {marker}")\nx = {{"a": [1, 2], "b": [3, 4]}}\n',
    'data = {{"a": [open("{marker}", "w"), 2], "b": [3, 4]}}\n',
    'data = pd.DataFrame({{"a": [1, 2], "b": [__import__("os").system("touch {marker}"), 4]}})\n',
    'class T:\n    open("{marker}", "w")\nx = [[1, 2], [3, 4]]\n',
])
def test_the_file_is_never_run(tmp_path, code):
    marker = tmp_path / "ran"
    path = write(tmp_path, code.format(marker=marker))
    try:
        load_table(path)
    except LoadError:
        pass                     # fine: nothing readable
    assert not marker.exists()


def test_calculated_data_explains_what_to_do(tmp_path):
    path = write(tmp_path, 'import pandas as pd\ndf = pd.read_csv("x.csv")\nrows = [r for r in range(9)]\n')
    with pytest.raises(LoadError, match="to_csv"):
        load_table(path)


@pytest.mark.parametrize("code, message", [
    ("def broken(:\n", "isn't valid Python"),
    ("x = " + "[" * 5000 + "]" * 5000 + "\n", "valid Python"),   # deep nesting: an error, never a crash
    ("x = 1\n" * 900_000, "MB"),
])
def test_bad_or_huge_files_give_a_clear_error(tmp_path, code, message):
    with pytest.raises(LoadError, match=message):
        load_table(write(tmp_path, code))


def test_a_later_calculated_value_replaces_the_typed_one(tmp_path):
    path = write(tmp_path, 'sales = {"a": [1, 2], "b": [3, 4]}\nsales = clean(sales)\nother = [[1, 2], [3, 4]]\n')
    assert sheet_names(path) == ["other"]
