"""The cleaned data as a file to download, with every change visible, and optional filling of empty cells.

The Excel file has three sheets:
- "Cleaned data": the cleaned copy. Each touched cell is coloured by what happened to it, with a comment giving the
  original value and the reason.
- "Changes": one line per changed cell (and per removed row): original value -> new value, action, reason.
- "About": what the colours mean.

Filling empty cells is a guess, so it's only done for columns the user picks, it's marked in purple, and it goes into
the download only. The analysis keeps using the real values: medians in place of the missing ones would make the data
look more certain than it is (the spread shrinks and links between columns weaken).
"""

import io
from dataclasses import dataclass

import pandas as pd
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.comments import Comment
from openpyxl.styles import Font, PatternFill

from analyst.clean import Change, Cleaned
from analyst.loader import Table

# --- Filling empty cells ------------------------------------------------------------

FILL_LABELS = {
    "median": "Median (middle value)",
    "mean": "Average",
    "most_common": "Most common value",
    "unknown": '"Unknown"',
    "value": "A value I type",
}
_BY_KIND = {"number": ["median", "mean", "most_common", "value"], "text": ["most_common", "unknown", "value"]}


def fill_methods(kind: str) -> list[str]:
    """The ways a column of this kind may be filled. None for IDs and dates: a guessed order number or date is
    never right, it only looks right."""
    return _BY_KIND.get(kind, [])


@dataclass
class Fill:
    method: str           # a key of FILL_LABELS
    value: str = ""       # for "value": what the user typed


def fillable(cleaned: Cleaned) -> dict[str, int]:
    """{column: empty cells} for the columns that may be filled and have something to fill."""
    kinds = {c.name: c.kind for c in cleaned.report.columns}
    empty = cleaned.df.isna().sum()
    return {name: int(empty[name]) for name in cleaned.df.columns if fill_methods(kinds[name]) and empty[name]}


def fill_missing(cleaned: Cleaned, fills: dict[str, Fill]) -> tuple[pd.DataFrame, list[Change]]:
    """A copy of the cleaned data with the chosen columns' empty cells filled, and a Change for each column.
    Raises ValueError for a typed value that doesn't suit the column (text in a number column)."""
    df, changes = cleaned.df.copy(), []
    kinds = {c.name: c.kind for c in cleaned.report.columns}
    for column, fill in fills.items():
        if fill.method not in fill_methods(kinds.get(column, "")):
            continue
        present, rows = df[column].dropna(), df.index[df[column].isna()].tolist()
        if not rows:
            continue
        if fill.method == "value":
            value = fill.value.strip()
            if not value:
                continue
            if kinds[column] == "number":
                try:
                    value = float(value.replace(",", ""))
                except ValueError:
                    raise ValueError(f"'{fill.value}' isn't a number, so it can't fill {column}.") from None
        elif fill.method == "unknown":
            value = "Unknown"
        elif present.empty:                     # nothing to take a median or most common value from
            continue
        elif fill.method == "median":
            value = float(present.median())
        elif fill.method == "mean":
            value = float(present.mean())
        else:
            value = present.mode().iloc[0]
        if kinds[column] == "number":
            value = round(float(value), 2)
            numbers = pd.to_numeric(present, errors="coerce").dropna()
            if value.is_integer() and (numbers % 1 == 0).all():
                value = int(value)              # whole numbers stay whole: 4, not 4.0
        df[column] = df[column].astype(object)  # so a column of numbers can take the value without complaint
        df.loc[rows, column] = value
        label = FILL_LABELS[fill.method].split(" (")[0].lower()
        what = f"Filled with the value you typed: {_show(value)}" if fill.method == "value" else \
            'Filled with "Unknown"' if fill.method == "unknown" else f"Filled with the {label}: {_show(value)}"
        changes.append(Change("filled", column, rows, what))
    return df, changes


# --- The Excel file -----------------------------------------------------------------

COLOURS = {"fixed": "C6EFCE", "left out": "FFC7CE", "kept": "FFEB9C", "filled": "E4D7F5"}   # green, red, yellow, purple
MEANING = {
    "fixed": ("Fixed", "A safe correction: the meaning didn't change (one spelling, a real date or number, a "
                       "placeholder like N/A read as empty)."),
    "left out": ("Left out", "Certainly or very probably wrong, and the right value is unknown, so the cell was emptied "
                             "rather than guessed."),
    "kept": ("Kept: please check", "Might be wrong, might be real. It's unchanged and included in the analysis."),
    "filled": ("Filled in", "Was empty, and filled the way you chose. A guess: in the download only, not in the analysis."),
}
STRONGEST = ["filled", "left out", "fixed", "kept"]   # a cell with several changes takes the colour of the first
MAX_COMMENTS = 5000          # comments make big files slow to write and open; the Changes sheet always has everything
MAX_TEXT = 32_000            # Excel's limit for one cell is 32,767 characters


def cleaned_excel(table: Table, cleaned: Cleaned, fills: dict[str, Fill] | None = None) -> bytes:
    """The cleaned data (plus any filling) as an .xlsx file, with every change coloured and listed."""
    df, fill_changes = fill_missing(cleaned, fills or {})
    changes = cleaned.changes + fill_changes
    cells, whole_rows = _changes_by_cell(changes, df)

    book = Workbook(write_only=True)            # write-only streams rows to the file: fine for 200,000 rows
    _data_sheet(book, table, df, cells, whole_rows)
    removed = [(row, c) for c in changes if c.column is None for row in c.rows if row not in df.index]
    _changes_sheet(book, table, df, cells, whole_rows, removed)
    _about_sheet(book, table, len(cells) > MAX_COMMENTS)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _changes_by_cell(changes: list[Change], df: pd.DataFrame) -> tuple[dict, dict]:
    """{(row, column): [(action, reason), ...]} and {row: [(action, reason), ...]} for changes about whole rows."""
    cells: dict[tuple[int, str], list] = {}
    whole_rows: dict[int, list] = {}
    for change in changes:
        for row in change.rows:
            if change.column is None:
                if row in df.index:             # removed rows have no cells left; they're listed separately
                    whole_rows.setdefault(row, []).append((change.action, change.what))
            elif row in df.index:
                cells.setdefault((row, change.column), []).append((change.action, change.what))
    return cells, whole_rows


def _data_sheet(book, table: Table, df: pd.DataFrame, cells: dict, whole_rows: dict) -> None:
    sheet = book.create_sheet("Cleaned data")
    sheet.freeze_panes = "B2"
    headers = ["file_row"] + list(df.columns)
    for i, name in enumerate(headers):
        sheet.column_dimensions[_letter(i)].width = max(10, min(40, len(str(name)) + 4))
    sheet.append([_bold(sheet, h) for h in headers])
    comments = 0
    for row, values in zip(df.index, df.itertuples(index=False)):
        out = [WriteOnlyCell(sheet, value=int(row))]
        for column, value in zip(df.columns, values):
            cell = _cell(sheet, value)
            found = cells.get((row, column), []) + whole_rows.get(row, [])
            if found:
                action = min((a for a, _ in found), key=STRONGEST.index)
                cell.fill = PatternFill("solid", start_color=COLOURS[action])
                if comments < MAX_COMMENTS and ((row, column) in cells or column == df.columns[0]):
                    original = _original(table, row, column)
                    reasons = "; ".join(dict.fromkeys(reason for _, reason in found))
                    cell.comment = Comment(f"Original: {original}\n{reasons}"[:2000], "AI Data Analyst",
                                           width=300, height=110)
                    comments += 1
            out.append(cell)
        sheet.append(out)


def _changes_sheet(book, table: Table, df: pd.DataFrame, cells: dict, whole_rows: dict, removed: list) -> None:
    sheet = book.create_sheet("Changes")
    sheet.freeze_panes = "A2"
    headers = ["File row", "Column", "Original value", "New value", "Action", "Reason"]
    for i, width in enumerate([10, 18, 26, 26, 18, 70]):
        sheet.column_dimensions[_letter(i)].width = width
    sheet.append([_bold(sheet, h) for h in headers])
    lines = []
    for (row, column), found in cells.items():
        for action, reason in found:
            lines.append((row, column, _original(table, row, column), _show(df.at[row, column]), action, reason))
    for row, found in whole_rows.items():
        for action, reason in found:
            lines.append((row, "(whole row)", "", "", action, reason))
    for row, change in removed:
        lines.append((row, "(whole row)", _original_row(table, row), "(row removed)", change.action, change.what))
    for row, column, original, new, action, reason in sorted(lines, key=lambda x: (x[0], str(x[1]))):
        label = _cell(sheet, MEANING[action][0])
        label.fill = PatternFill("solid", start_color=COLOURS[action])
        sheet.append([int(row), _cell(sheet, column), _cell(sheet, original), _cell(sheet, new), label, _cell(sheet, reason)])


def _about_sheet(book, table: Table, comments_capped: bool) -> None:
    sheet = book.create_sheet("About")
    sheet.column_dimensions["A"].width = 22
    sheet.column_dimensions["B"].width = 100
    where = table.source + (f", sheet '{table.sheet}'" if table.sheet else "")
    sheet.append([_bold(sheet, "Cleaned copy of"), where])
    sheet.append(["", "Your original file is unchanged. 'file_row' is each row's line number in it."])
    sheet.append([])
    sheet.append([_bold(sheet, "Colour"), _bold(sheet, "Meaning")])
    for action, (label, meaning) in MEANING.items():
        cell = WriteOnlyCell(sheet, value=label)
        cell.fill = PatternFill("solid", start_color=COLOURS[action])
        sheet.append([cell, meaning])
    sheet.append([])
    sheet.append(["", "Every coloured cell has a comment with its original value and the reason. "
                      "The Changes sheet lists them all, including removed rows."])
    if comments_capped:
        sheet.append(["", f"This file has many changes, so only the first {MAX_COMMENTS:,} cells have comments. "
                          "The Changes sheet still lists every one."])


# --- Small helpers --------------------------------------------------------------------

def _cell(sheet, value) -> WriteOnlyCell:
    """A cell holding the value as Excel understands it. Text is always text: a cell starting with '=' is never
    turned into a formula that Excel would run."""
    if value is None or (not isinstance(value, str) and pd.isna(value)):
        return WriteOnlyCell(sheet, value=None)
    if isinstance(value, pd.Timestamp):
        cell = WriteOnlyCell(sheet, value=value.to_pydatetime())
        cell.number_format = "yyyy-mm-dd" if value == value.normalize() else "yyyy-mm-dd hh:mm"
        return cell
    if hasattr(value, "item"):                  # numpy numbers -> plain Python numbers
        value = value.item()
    if isinstance(value, str):
        cell = WriteOnlyCell(sheet, value=value[:MAX_TEXT])
        cell.data_type = "s"
        return cell
    return WriteOnlyCell(sheet, value=value)


def _bold(sheet, text: str) -> WriteOnlyCell:
    cell = _cell(sheet, text)
    cell.font = Font(bold=True)
    return cell


def _original(table: Table, row: int, column: str) -> str:
    """The cell as it was in the file."""
    try:
        value = table.df.at[row, column]
    except KeyError:
        return ""
    return "(empty)" if value is None or (not isinstance(value, str) and pd.isna(value)) else _show(value)


def _original_row(table: Table, row: int) -> str:
    """A removed row as it was in the file, e.g. "ORD-0086 | 2024-03-02 | UAE | …"."""
    if row not in table.df.index:
        return ""
    return " | ".join(_original(table, row, column) for column in table.df.columns)[:300]


def _show(value) -> str:
    if value is None or (not isinstance(value, str) and pd.isna(value)):
        return "(empty)"
    if isinstance(value, pd.Timestamp):
        return value.strftime("%Y-%m-%d") if value == value.normalize() else str(value)
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, str) and value.endswith(".0") and value[:-2].lstrip("-").isdigit():
        return value[:-2]                       # "120000.0" as Excel or pandas wrote it -> "120000"
    return str(value)


def _letter(i: int) -> str:
    """Column letter: 0 -> A, 26 -> AA."""
    letters = ""
    i += 1
    while i:
        i, rest = divmod(i - 1, 26)
        letters = chr(65 + rest) + letters
    return letters
