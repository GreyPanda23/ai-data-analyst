"""Tell raw data from report-style sheets, and read the report-style ones.

Raw data ("records"): one row per order, customer or event. Report-style ("statement"): one row per
line item and one column per period, with headings and totals between them, like a P&L. Rules made
for raw data give nonsense on a statement: a heading isn't a row with missing values.
"""

import re
from dataclasses import dataclass

import pandas as pd

from analyst.loader import Table
from analyst.parsing import to_numbers

# Spelled out, because "starts with mar" would also match Market
_MONTH = (r"(jan(uary)?|feb(ruary)?|mar(ch)?|apr(il)?|may|june?|july?|aug(ust)?|sept?(ember)?"
          r"|oct(ober)?|nov(ember)?|dec(ember)?)")
_YEAR = r"(fy\s?)?'?((19|20)\d\d([-/]\d\d)?|\d\d)"
PERIOD = re.compile(
    rf"((fy\s?)?(19|20)\d\d([-/]\d\d)?[aefb]?|fy\s?\d\d|[qh][1-4]([\s'/-]*{_YEAR})?|{_YEAR}[\s-]*[qh][1-4]"
    rf"|{_MONTH}([\s'/-]*{_YEAR})?|(year|month|y|m)\s?\d\d?|(19|20)\d\d-(0[1-9]|1[0-2]))(\s*\(.*\))?", re.IGNORECASE)
TOTAL = re.compile(r"(grand\s|sub[\s-]?)?total\b", re.IGNORECASE)
PERCENT = re.compile(r"%|percent|\bpct\b", re.IGNORECASE)
RATE = re.compile(r"\b(rate|margin|share|ctr)\b", re.IGNORECASE)
EXCEL_ERROR = re.compile(r"#(REF!|DIV/0!|VALUE!|NAME\?|N/A|NUM!|NULL!)")
MAX_STATEMENT_ROWS = 500


@dataclass
class Statement:
    """lines: one row per line item (index = row in the file), with section, item, percent and one
    number column per period. total_of: for totals that were confirmed, the rows they add up."""
    lines: pd.DataFrame
    periods: list[str]
    raw: pd.DataFrame                  # the period cells as written
    was_text: pd.DataFrame             # True where a number was stored as text
    total_of: dict[int, list[int]]
    skipped_text_rows: int


def clean_label(value) -> str:
    """'✅  Ad Revenue (INR)' -> 'Ad Revenue (INR)': no emoji, bullets or indentation."""
    return re.sub(r"^[^\w(%₹$€£]+", "", " ".join(str(value).split())).strip() or str(value).strip()


def read_statement(table: Table) -> Statement | None:
    """Read the table as a statement, or return None if it doesn't look like one."""
    df = table.df
    if len(df) > MAX_STATEMENT_ROWS or len(df.columns) < 3:
        return None
    section = ""
    columns = [c for c in df.columns if PERIOD.fullmatch(str(c).strip())]
    if len(columns) >= 2:
        periods = [str(c) for c in columns]
    else:   # the periods may start further down, below a block of text
        for position, (_, row) in enumerate(df.iterrows()):
            columns = [c for c in df.columns[1:] if pd.notna(row[c]) and PERIOD.fullmatch(str(row[c]).strip())]
            if len(columns) >= 2 and len({str(row[c]) for c in columns}) == len(columns):
                periods = [str(row[c]).strip() for c in columns]
                section = _section_name(row.iloc[0]) if pd.notna(row.iloc[0]) else ""
                df = df.iloc[position + 1:]
                break
        else:
            return None
    label = df.columns[0]
    if label in columns or df.empty:
        return None
    for other in df.columns[1:]:   # other number columns mean these are records with many fields
        present = df[other].dropna()
        if other not in columns and len(present) and to_numbers(present, table.typed)[0].notna().mean() > 0.5:
            return None

    cells = df[columns].copy()
    cells.columns = periods
    parsed = {p: to_numbers(cells[p], table.typed) for p in periods}
    numbers = pd.DataFrame({p: n for p, (n, _) in parsed.items()})
    was_text = pd.DataFrame({p: t for p, (_, t) in parsed.items()})
    error = cells.map(lambda v: isinstance(v, str) and EXCEL_ERROR.fullmatch(v.strip()) is not None)

    items, text_rows = [], 0
    for row in df.index:
        name = df.at[row, label]
        if cells.loc[row].isna().all():
            if pd.notna(name):
                section = _section_name(name)
        elif numbers.loc[row].isna().all() and not error.loc[row].any():
            text_rows += 1                       # words in the period columns, e.g. "Risk: HIGH"
        else:
            items.append((row, section, clean_label(name) if pd.notna(name) else f"(row {row})"))
    if not items:
        return None
    rows = [r for r, _, _ in items]
    lines = pd.DataFrame({"section": [s for _, s, _ in items], "item": [i for _, _, i in items]}, index=rows)
    values = numbers.loc[rows]
    lines["percent"] = [bool(PERCENT.search(i)) or bool(RATE.search(i) and values.loc[r].abs().max() <= 1.5)
                        for r, _, i in items]
    lines = lines.join(values)
    return Statement(lines, periods, cells.loc[rows], was_text.loc[rows], _confirm_totals(lines, periods), text_rows)


def _section_name(value) -> str:
    """'INFRASTRUCTURE COSTS  (verified…)' -> 'Infrastructure costs'"""
    name = re.sub(r"\s*[(|].*$", "", clean_label(value)) or clean_label(value)
    return name.capitalize() if name.isupper() and len(name) > 4 and "&" not in name else name


def lines_above(lines: pd.DataFrame, row: int, confirmed: dict[int, list[int]]) -> list[int]:
    """The line items a total should add up: those above it, back to the previous total or heading."""
    rows = []
    for above in reversed(lines.index[lines.index < row]):
        if above in confirmed or lines.at[above, "section"] != lines.at[row, "section"]:
            break
        if not lines.at[above, "percent"]:
            rows.append(above)
    return rows[::-1]


def adds_up(lines: pd.DataFrame, periods: list[str], row: int, parts: list[int]) -> pd.Series:
    """Per period: does the total equal the sum of these rows?"""
    total = lines.loc[row, periods].astype(float)
    return (lines.loc[parts, periods].astype(float).sum() - total).abs() <= (total.abs() * 0.0005).clip(lower=0.5)


def _confirm_totals(lines: pd.DataFrame, periods: list[str]) -> dict[int, list[int]]:
    confirmed: dict[int, list[int]] = {}
    for row in lines.index:
        if not TOTAL.match(lines.at[row, "item"]) or lines.at[row, "percent"]:
            continue
        previous = list(confirmed)
        # Either the lines above it, or a total of totals ("Total costs" = infrastructure + operating)
        for parts in [lines_above(lines, row, confirmed), *(previous[-k:] for k in range(2, len(previous) + 1))]:
            if len(parts) >= 2 and adds_up(lines, periods, row, parts).all():
                confirmed[row] = parts
                break
    return confirmed
