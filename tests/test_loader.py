import pytest
from openpyxl import Workbook

import config
from analyst.loader import LoadError, load_table, sheet_names


def write(tmp_path, content, name="t.csv", encoding="utf-8"):
    path = tmp_path / name
    path.write_bytes(content.encode(encoding))
    return path


def excel(tmp_path, *rows):
    book = Workbook()
    for row in rows:
        book.active.append(row)
    path = tmp_path / "t.xlsx"
    book.save(path)
    return path


def test_cells_are_kept_as_written_with_file_row_numbers(tmp_path):
    table = load_table(write(tmp_path, 'id,price\n001,"AED 1,600"\n\n002,N/A\n003,\n'))
    assert table.df["id"].tolist() == ["001", "002", "003"]          # leading zeros survive
    assert table.df["price"].tolist() == ["AED 1,600", "N/A", None]
    assert table.df.index.tolist() == [2, 4, 5]                      # the blank line still counts


def test_semicolons_and_windows_encoding(tmp_path):
    table = load_table(write(tmp_path, "Name;Straße\nJosé;12,5\nZoë;3,0\n", encoding="cp1252"))
    assert table.df["Name"].tolist() == ["José", "Zoë"]
    assert len(table.notes) == 2


def test_utf16_from_excel(tmp_path):
    assert load_table(write(tmp_path, "a\tb\n1\t2\n3\t4\n", encoding="utf-16")).df.shape == (2, 2)


def test_excel_made_for_people(tmp_path):
    path = excel(tmp_path, ["Budget 2025"], [], ["Team", "Cost"], ["A", 10], ["B", 20], ["Grand Total", 30])
    table = load_table(path)
    assert table.df.index.tolist() == [4, 5]
    assert table.df["Cost"].tolist() == [10, 20]
    assert "title row" in table.notes[0] and "total row" in table.notes[1]


def test_sample_targets():
    path = config.SAMPLES_DIR / "targets_2025.xlsx"
    assert sheet_names(path) == ["Targets 2025", "Notes"]
    assert load_table(path).df["Region"].tolist() == ["UAE", "KSA", "Oman", "Qatar"]


def test_a_name_starting_with_total_is_not_a_total_row(tmp_path):
    table = load_table(write(tmp_path, "company,sales\nTotalEnergies,5\nTotal Tools,6\nTotal,11\n"))
    assert table.df["company"].tolist() == ["TotalEnergies", "Total Tools"]


def test_year_headers_below_a_title(tmp_path):
    table = load_table(excel(tmp_path, ["Revenue by region"], ["Region", 2023, 2024, 2025], ["A", 1, 2, 3], ["B", 4, 5, 6]))
    assert list(table.df.columns) == ["Region", "2023", "2024", "2025"]


def test_repeated_or_blank_names(tmp_path):
    table = load_table(excel(tmp_path, ["Region", "Sales", "Sales", None], ["A", 1, 2, "x"], ["B", 3, 4, "y"]))
    assert list(table.df.columns) == ["Region", "Sales", "Sales_2", "column_4"]


def test_names_that_differ_only_in_capitals(tmp_path):
    assert list(load_table(write(tmp_path, "Sales,sales\n1,2\n3,4\n")).df.columns) == ["Sales", "sales_2"]


def test_rows_wider_than_the_header_are_kept_and_noted(tmp_path):
    table = load_table(write(tmp_path, "name,amount\nA,1\nB,1,600\nC,2\n"))
    assert table.df.loc[3].tolist() == ["B", "1", "600"]
    assert any("more cells than the header" in n for n in table.notes)


@pytest.mark.parametrize("name, content, message", [
    ("t.csv", "", "empty"), ("t.csv", "a,b\n", "no data rows"), ("t.pdf", "x", "Can't read"),
    ("t.xls", "x", "save it as .xlsx"), ("t.xlsx", "not a workbook", "damaged or password-protected"),
])
def test_unreadable_files_say_why(tmp_path, name, content, message):
    with pytest.raises(LoadError, match=message):
        load_table(write(tmp_path, content, name))


def test_missing_file_and_sheet():
    with pytest.raises(LoadError, match="not found"):
        load_table("nope.csv")
    with pytest.raises(LoadError, match="Sheets: Targets 2025, Notes"):
        load_table(config.SAMPLES_DIR / "targets_2025.xlsx", "Sales")
