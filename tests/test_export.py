"""The Excel download and filling of empty cells: small made-up files, no internet."""

import io

import pandas as pd
import pytest
from openpyxl import load_workbook

from analyst.clean import clean
from analyst.export import COLOURS, Fill, cleaned_excel, fill_methods, fill_missing, fillable
from analyst.loader import load_table
from analyst.quality import check_quality

# 40 orders with planted problems: a spelling (row 3), a negative unit count (row 5), an empty rating (row 6),
# an exact copy of row 2 (row 42), and a cell that starts with "=" (row 7).
LINES = ["order_id,region,units,rating,note"]
for i in range(40):
    region = "uae" if i == 1 else ["UAE", "KSA", "Oman"][i % 3]
    units = -5 if i == 3 else 2 + i % 5
    rating = "" if i == 4 else 3 + i % 3
    note = "=HYPERLINK(\"http://x\")" if i == 5 else ""
    LINES.append(f"ORD-{i:03d},{region},{units},{rating},{note}")
LINES.append(LINES[1])


@pytest.fixture
def data(tmp_path):
    path = tmp_path / "orders.csv"
    path.write_text("\n".join(LINES) + "\n")
    table = load_table(path)
    return table, clean(check_quality(table))


def workbook(table, cleaned, fills=None):
    return load_workbook(io.BytesIO(cleaned_excel(table, cleaned, fills)))


def cell(book, row: int, column: str):
    """The cell of a file row and column on the Cleaned data sheet."""
    sheet = book["Cleaned data"]
    headers = [c.value for c in sheet[1]]
    for line in sheet.iter_rows(min_row=2):
        if line[0].value == row:
            return line[headers.index(column)]
    raise KeyError(row)


def colour(c) -> str:
    return c.fill.start_color.rgb[-6:] if c.fill and c.fill.fill_type else ""


def test_three_sheets_and_the_cleaned_values(data):
    table, cleaned = data
    book = workbook(table, cleaned)
    assert book.sheetnames == ["Cleaned data", "Changes", "About"]
    sheet = book["Cleaned data"]
    assert sheet.max_row - 1 == len(cleaned.df)          # one line per kept row
    assert cell(book, 3, "region").value == "UAE"


def test_each_kind_of_change_is_coloured_and_explained(data):
    table, cleaned = data
    book = workbook(table, cleaned, {"rating": Fill("median")})
    fixed, left_out, filled = cell(book, 3, "region"), cell(book, 5, "units"), cell(book, 6, "rating")
    assert colour(fixed) == COLOURS["fixed"] and "Original: uae" in fixed.comment.text
    assert colour(left_out) == COLOURS["left out"] and left_out.value is None and "Original: -5" in left_out.comment.text
    assert colour(filled) == COLOURS["filled"] and filled.value == 4 and "median" in filled.comment.text
    assert colour(cell(book, 2, "region")) == ""          # untouched cells stay plain


def test_the_changes_sheet_lists_every_change_and_removed_rows(data):
    table, cleaned = data
    lines = list(workbook(table, cleaned)["Changes"].iter_rows(values_only=True))
    assert lines[0] == ("File row", "Column", "Original value", "New value", "Action", "Reason")
    assert (3, "region", "uae", "UAE") == lines[[l[:2] for l in lines].index((3, "region"))][:4]
    removed = [l for l in lines if l[3] == "(row removed)"]
    assert len(removed) == 1 and removed[0][0] == 42 and removed[0][2].startswith("ORD-000 | UAE")


def test_text_starting_with_equals_stays_text(data):
    table, cleaned = data
    note = cell(workbook(table, cleaned), 7, "note")
    assert note.value.startswith("=HYPERLINK") and note.data_type == "s"   # shown, never run as a formula


def test_nothing_is_filled_unless_chosen(data):
    table, cleaned = data
    before = cleaned.df.copy()
    lines = list(workbook(table, cleaned)["Changes"].iter_rows(values_only=True))
    assert not any(l[4] == "Filled in" for l in lines)
    filled, _ = fill_missing(cleaned, {"rating": Fill("median")})
    pd.testing.assert_frame_equal(cleaned.df, before)      # the analysis copy is never changed
    assert filled["rating"].isna().sum() == 0


def test_ids_and_dates_cannot_be_filled(data):
    table, cleaned = data
    assert fill_methods("id") == [] and fill_methods("date") == []
    assert "order_id" not in fillable(cleaned)
    df, changes = fill_missing(cleaned, {"order_id": Fill("value", "ORD-999")})
    assert changes == [] and df.equals(cleaned.df)


@pytest.mark.parametrize("fill, expected", [
    (Fill("median"), 4), (Fill("mean"), 3.97), (Fill("most_common"), 3), (Fill("value", "2.5"), 2.5)])
def test_number_fills(data, fill, expected):
    _, cleaned = data
    df, changes = fill_missing(cleaned, {"rating": fill})
    assert df.at[6, "rating"] == expected and changes[0].rows == [6] and changes[0].action == "filled"


def test_text_fills_and_a_wrong_typed_value(data):
    _, cleaned = data
    df, _ = fill_missing(cleaned, {"note": Fill("unknown")})
    assert df.at[2, "note"] == "Unknown"
    with pytest.raises(ValueError, match="isn't a number"):
        fill_missing(cleaned, {"rating": Fill("value", "four")})
