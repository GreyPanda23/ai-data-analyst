"""Read CSV and Excel files into a table, keeping every cell exactly as it was written.

Nothing is converted here. If pandas guessed the types, "AED 1,600" or a blank written as "N/A"
would already be changed before the quality check could report it.

The table's index is the row number in the original file, so a problem can be looked up in Excel.
"""

import csv
import io
import re
import statistics
from dataclasses import dataclass, field
from pathlib import Path
from zipfile import BadZipFile

import pandas as pd
from openpyxl import load_workbook

import config
from analyst.pyfile import PyTable, find_tables

TOTAL_ROW = re.compile(r"(grand |sub[ -]?)?totals?:?", re.IGNORECASE)
HEADER_SEARCH_ROWS = 20


class LoadError(ValueError):
    """The file can't be read as a table; the message says why."""


@dataclass
class Table:
    df: pd.DataFrame              # cells as written; None = empty cell
    source: str                   # file name
    sheet: str | None = None      # Excel sheet name
    typed: bool = False           # True for Excel, where numbers and dates have real types
    notes: list[str] = field(default_factory=list)   # what the loader skipped or assumed


def sheet_names(path: str | Path) -> list[str]:
    """Sheet names of an Excel file, table names of a Python file, or [] for a CSV."""
    path = Path(path)
    if path.suffix.lower() == ".py":
        return [t.name for t in _python_tables(path)[0]]
    if path.suffix.lower() != ".xlsx":
        return []
    book = _open_workbook(path)
    try:
        return [s.title for s in book.worksheets]
    finally:
        book.close()


def load_table(path: str | Path, sheet: str | None = None) -> Table:
    """Load a CSV file, one sheet of an Excel file, or one table typed into a Python file (the first by default)."""
    path = Path(path)
    if not path.exists():
        raise LoadError(f"File not found: {path}")
    suffix = path.suffix.lower()
    if suffix == ".xls":
        raise LoadError("Old .xls files aren't supported. Open it in Excel and save it as .xlsx.")
    if suffix not in config.SUPPORTED_EXTENSIONS:
        raise LoadError(f"Can't read {suffix or 'this kind of'} files. Use: "
                        f"{', '.join(sorted(config.SUPPORTED_EXTENSIONS))}")
    notes: list[str] = []
    if suffix == ".py":
        sheet, rows = _read_python(path, sheet, notes)
        return Table(_to_frame(rows, notes), path.name, sheet, typed=True, notes=notes)
    if suffix == ".csv":
        rows = _read_csv(path, notes)
    else:
        sheet, rows = _read_sheet(path, sheet, notes)
    return Table(_to_frame(rows, notes), path.name, sheet, typed=suffix == ".xlsx", notes=notes)


def _read_csv(path: Path, notes: list[str]) -> list[tuple[int, list]]:
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")   # what Excel on Windows often writes
        notes.append("The file isn't UTF-8, so it was read as Windows text (cp1252). Check accented letters.")
    try:
        delimiter = csv.Sniffer().sniff(text[:20_000], delimiters=",;\t|").delimiter
    except csv.Error:
        delimiter = ","
    if delimiter != ",":
        notes.append(f"Columns are separated by {'tabs' if delimiter == chr(9) else repr(delimiter)}, not commas.")
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    try:
        # line_num is the line a row ENDS on, so cells with line breaks don't shift the numbers after them
        return [(reader.line_num, row) for row in reader]
    except csv.Error as e:
        raise LoadError(f"{path.name} isn't a readable CSV file: {e}") from None


def _python_tables(path: Path) -> tuple[list[PyTable], list[str]]:
    raw = path.read_bytes()
    try:
        return find_tables(raw.decode("utf-8-sig"))
    except UnicodeDecodeError:
        raise LoadError(f"{path.name} isn't a UTF-8 text file.") from None
    except ValueError as e:
        raise LoadError(f"{path.name}: {e}") from None


def _read_python(path: Path, name: str | None, notes: list[str]) -> tuple[str, list[tuple[int, list]]]:
    """Read a table typed into a .py file. The file is parsed, never run (see analyst/pyfile.py)."""
    tables, skipped = _python_tables(path)
    if not tables:
        raise LoadError("No table typed into this Python file was found. It can only be read, not run, so data the "
                        "code calculates or loads isn't visible. Run it yourself, save the result with "
                        "df.to_csv('data.csv', index=False), and open the CSV instead.")
    names = [t.name for t in tables]
    if name is None:
        name = names[0]
        if len(names) > 1:
            notes.append(f"Read the table '{name}'. Other tables in the file: {', '.join(names[1:])}.")
    if name not in names:
        raise LoadError(f"No table called '{name}'. Tables: {', '.join(names)}")
    table = tables[names.index(name)]
    notes.append("Read from the Python file without running it." + (
        " Row numbers are line numbers in the file." if table.numbered_by_line else
        " Row numbers count the entries from 1, because several are on one line."))
    if skipped:
        notes.append(f"Not readable without running the code, so left out: {', '.join(skipped[:8])}"
                     f"{' and more' if len(skipped) > 8 else ''}.")
    return name, table.rows


def _open_workbook(path: Path):
    try:
        return load_workbook(path, read_only=True, data_only=True)
    except (BadZipFile, KeyError, OSError, ValueError):
        raise LoadError(f"{path.name} can't be opened. It may be damaged or password-protected.") from None


def _read_sheet(path: Path, sheet: str | None, notes: list[str]) -> tuple[str, list[tuple[int, list]]]:
    book = _open_workbook(path)
    try:
        names = [s.title for s in book.worksheets]
        if sheet is None:
            sheet = names[0]
            if len(names) > 1:
                notes.append(f"Read sheet '{sheet}'. Other sheets: {', '.join(names[1:])}.")
        if sheet not in names:
            raise LoadError(f"No sheet called '{sheet}'. Sheets: {', '.join(names)}")
        worksheet = book[sheet]
        worksheet.reset_dimensions()   # some programs store a wrong size, which would cut rows off
        return sheet, [(i, list(row)) for i, row in enumerate(worksheet.iter_rows(values_only=True), start=1)]
    finally:
        book.close()


def _is_empty(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _find_header(rows: list[tuple[int, list]]) -> int:
    """Position of the header: the first row about as wide as the table and made mostly of text.

    Reports made for people often have title lines above it, which fill only one or two cells.
    """
    filled = [sum(not _is_empty(v) for v in row) for _, row in rows]
    width = statistics.median(filled[:200])
    for i, (_, row) in enumerate(rows[:HEADER_SEARCH_ROWS]):
        labels = sum(_is_label(v) for v in row)
        if filled[i] >= 0.6 * width and labels >= filled[i] / 2:
            return i
    return 0


def _is_label(value) -> bool:
    """Could this cell be a column name? Text, or a year such as 2025."""
    if isinstance(value, str) and not _is_empty(value) and not re.fullmatch(r"[\d.,\s-]+", value):
        return True
    return re.fullmatch(r"(19|20)\d\d", str(value).strip()) is not None


def _to_frame(rows: list[tuple[int, list]], notes: list[str]) -> pd.DataFrame:
    rows = [(n, row) for n, row in rows if not all(_is_empty(v) for v in row)]
    if not rows:
        raise LoadError("The file is empty.")
    start = _find_header(rows)
    if start:
        notes.append(f"Skipped {start} title row(s) above the header (header is row {rows[start][0]}).")
    header, body = rows[start][1], rows[start + 1:]

    totals = [n for n, row in body if _is_total(row)]
    if totals:
        notes.append(f"Left out total row(s) {', '.join(map(str, totals))}, so nothing is counted twice.")
        body = [(n, row) for n, row in body if not _is_total(row)]
    if not body:
        raise LoadError("No table found: there are no data rows under the header.")

    width = max(len(header), max(len(row) for _, row in body))
    extra = [n for n, row in body if any(not _is_empty(v) for v in row[len(header):])]
    if extra:
        notes.append(f"{len(extra)} row(s) have more cells than the header, e.g. row {extra[0]}. "
                     "A comma inside a value may have split it.")
    data = [[None if _is_empty(v) else v for v in row] + [None] * (width - len(row)) for _, row in body]
    df = pd.DataFrame(data, columns=_column_names(header, width, notes), index=[n for n, _ in body], dtype=object)
    df.index.name = "row"
    unnamed_empty = [c for i, c in enumerate(df.columns)
                     if (i >= len(header) or _is_empty(header[i])) and df[c].isna().all()]
    return df.drop(columns=unnamed_empty)


def _is_total(row: list) -> bool:
    first = next((v for v in row if not _is_empty(v)), None)
    return isinstance(first, str) and TOTAL_ROW.fullmatch(first.strip()) is not None


def _column_names(header: list, width: int, notes: list[str]) -> list[str]:
    """Header text, with blanks named and repeats numbered, so every column name is unique.

    Sales and sales count as a repeat, because SQL doesn't see a difference.
    """
    names: list[str] = []
    for i in range(width):
        value = header[i] if i < len(header) else None
        base = f"column_{i + 1}" if _is_empty(value) else " ".join(str(value).split())
        name, n = base, 2
        while name.lower() in (other.lower() for other in names):
            name, n = f"{base}_{n}", n + 1
        if n > 2:
            notes.append(f"Column name '{base}' is used more than once; renamed one to '{name}'.")
        names.append(name)
    return names
