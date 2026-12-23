"""Make an analysis-ready copy of the data. The original is never changed, and every change is logged.

Three kinds of action, depending on how sure we can be:
- "fixed":    safe, the meaning doesn't change (one spelling, real dates, plain numbers, exact copies removed)
- "left out": certainly or very probably wrong, and the right value is unknown. The cell is ignored, not guessed.
- "kept":     might be wrong or might be real. It stays in, and a person should look at it.
"""

from dataclasses import dataclass

import pandas as pd

import config
from analyst.quality import Report

FIXED = {
    "spelling": "Changed to one spelling",
    "date_format": "Read as real dates",
    "number_as_text": "Converted to numbers",
    "placeholder": "Treated as missing",
}
LEFT_OUT = {
    "impossible_date": "Date doesn't exist",
    "not_a_date": "Not a date",
    "not_a_number": "Not a number",
    "negative": "Negative where only positive values are expected",
    "over_100_percent": "Percentage above 100",
    "off_scale": "Above the rating scale",
    "decimal_slip": "Probably a slipped decimal point",
}
KEPT = {"repeated_id", "formula", "extreme", "possible_typo", "ambiguous_date"}


@dataclass
class Change:
    action: str           # "fixed", "left out" or "kept"
    column: str | None    # None = whole rows
    rows: list[int]
    what: str


@dataclass
class Cleaned:
    df: pd.DataFrame      # real numbers and dates; same row numbers as the file
    changes: list[Change]
    report: Report


def clean(report: Report) -> Cleaned:
    """Apply the safe fixes from a quality report to a copy of raw data (layout "records")."""
    df = pd.DataFrame({c.name: c.values for c in report.columns})
    changes = []
    for issue in report.issues:
        if issue.check in FIXED:
            if issue.replacements:
                df[issue.column] = df[issue.column].replace(issue.replacements)
            changes.append(Change("fixed", issue.column, issue.rows, FIXED[issue.check]))
        elif issue.check == "duplicate_rows":
            if issue.severity == "high":
                df = df.drop(index=issue.rows)
                changes.append(Change("fixed", None, issue.rows, "Removed exact copies of other rows"))
            else:
                changes.append(Change("kept", None, issue.rows, issue.message))
        elif issue.check == "future_date" and issue.count / report.rows < config.RARE:
            df.loc[df.index.intersection(issue.rows), issue.column] = pd.NaT
            changes.append(Change("left out", issue.column, issue.rows, "Date in the future"))
        elif issue.check in LEFT_OUT:
            df.loc[df.index.intersection(issue.rows), issue.column] = None
            changes.append(Change("left out", issue.column, issue.rows, LEFT_OUT[issue.check]))
        elif issue.check in KEPT:
            changes.append(Change("kept", issue.column, issue.rows, issue.message))
    order = ("fixed", "left out", "kept")
    return Cleaned(df, sorted(changes, key=lambda c: order.index(c.action)), report)
