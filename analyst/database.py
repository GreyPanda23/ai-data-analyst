"""A locked, in-memory copy of the data that AI-written SQL may query.

Three layers keep it safe: it's a copy (the file can't change), DuckDB has no access to files or the
internet, and only a single SELECT is accepted.
"""

import threading
from dataclasses import dataclass

import duckdb
import pandas as pd

import config
from analyst.clean import Change, Cleaned
from analyst.quality import Report


class QueryError(ValueError):
    """The SQL was refused or failed; the message can be shown to the AI so it can correct itself."""


@dataclass
class Result:
    table: pd.DataFrame
    total_rows_cut: bool      # True if there were more rows than MAX_RESULT_ROWS


class Database:
    """The table is always called "data". file_row is the row number in the original file."""

    def __init__(self, df: pd.DataFrame, changes: list[Change] | None = None, statement: bool = False):
        self.df = df.dropna(axis=1, how="all")
        self.changes = changes or []
        self.statement = statement
        self._connection = duckdb.connect(":memory:", config={"enable_external_access": "false", "memory_limit": "1GB"})
        # A file this app cleaned earlier already has file_row; those original numbers are the useful ones
        self._has_file_row = "file_row" in (str(c).lower() for c in self.df.columns)
        copy = self.df if self._has_file_row else self.df.rename_axis("file_row").reset_index()
        self._connection.register("incoming", copy)
        self._connection.execute("CREATE TABLE data AS SELECT * FROM incoming")
        self._connection.unregister("incoming")
        self._connection.execute("SET lock_configuration = true")   # so a query can't switch file access back on

    @classmethod
    def from_report(cls, report: Report, cleaned: Cleaned | None) -> "Database":
        """Raw data as it is after cleaning; a report-style sheet as one row per line item and period."""
        if report.layout == "text":
            raise ValueError("This sheet is mostly text, so there's no data to ask about.")
        if report.statement is None:
            return cls(cleaned.df, cleaned.changes)
        s = report.statement
        lines = s.lines.rename(columns={"percent": "is_percent"}).assign(is_total=[r in s.total_of for r in s.lines.index])
        long = lines.rename_axis("file_row").reset_index().melt(
            ["file_row", "section", "item", "is_total", "is_percent"], s.periods, "period", "value")
        long["period_number"] = long["period"].map({p: i for i, p in enumerate(s.periods, start=1)})
        return cls(long.set_index("file_row"), statement=True)

    def query(self, sql: str) -> Result:
        try:
            statements = duckdb.extract_statements(sql)
        except duckdb.Error as e:
            raise QueryError(str(e)) from None
        if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
            raise QueryError("Only a single SELECT statement is allowed.")
        timer = threading.Timer(config.SQL_TIMEOUT, self._connection.interrupt)
        timer.start()
        try:
            cursor = self._connection.execute(statements[0])
            names = [d[0] for d in cursor.description]
            rows = cursor.fetchmany(config.MAX_RESULT_ROWS + 1)
        except duckdb.InterruptException:
            raise QueryError(f"The query took longer than {config.SQL_TIMEOUT} seconds.") from None
        except duckdb.Error as e:
            raise QueryError(str(e)) from None
        finally:
            timer.cancel()
        return Result(pd.DataFrame(rows[:config.MAX_RESULT_ROWS], columns=names), len(rows) > config.MAX_RESULT_ROWS)

    def describe(self) -> str:
        """The table for the AI: names, types and ranges. This text is all it learns before a query runs."""
        lines = [f'Table "data" ({len(self.df):,} rows)']
        if not self._has_file_row:
            lines.append('- "file_row" INTEGER: row number in the original file')
        for name in self.df.columns:
            values = self.df[name].dropna()
            kind = "TEXT"
            if pd.api.types.is_datetime64_any_dtype(values):
                kind, about = "TIMESTAMP", f"{values.min():%Y-%m-%d} to {values.max():%Y-%m-%d}"
            elif pd.api.types.is_bool_dtype(values):
                kind, about = "BOOLEAN", ""
            elif pd.api.types.is_numeric_dtype(values):
                kind, about = "NUMBER", f"{values.min():,.10g} to {values.max():,.10g}"
            elif values.nunique() <= (80 if self.statement else 30):
                about = "one of " + ", ".join(repr(str(v)) for v in values.unique())
            else:
                about = f"{values.nunique():,} different values, e.g. " + ", ".join(repr(str(v)) for v in values.unique()[:3])
            empty = int(self.df[name].isna().sum())
            lines.append(f'- "{name}" {kind}: {about}' + (f" ({empty} empty)" if empty else ""))
        return "\n".join(lines)
