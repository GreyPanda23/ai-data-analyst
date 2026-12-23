"""Find problems in a table. No AI: every check is a plain rule, so results are exact and repeatable.

The table is never changed. Each problem is reported with its rows and a suggested fix.

Run:  .venv/bin/python -m analyst.quality samples/sales_orders.csv [--sheet NAME]
"""

import argparse
import itertools
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher

import numpy as np
import pandas as pd

import config
from analyst.layout import EXCEL_ERROR, TOTAL, Statement, adds_up, lines_above, read_statement
from analyst.loader import LoadError, Table, load_table
from analyst.parsing import day_first, to_dates, to_numbers

SEVERITIES = ("high", "medium", "low", "info")   # info = worth knowing, not a problem


@dataclass
class Issue:
    check: str            # short name of the rule, e.g. "negative"
    column: str | None    # None = about whole rows
    severity: str
    rows: list[int]       # row numbers in the original file
    message: str
    suggestion: str
    replacements: dict[str, str] = field(default_factory=dict)   # spelling -> correct spelling

    @property
    def count(self) -> int:
        return len(self.rows)


@dataclass
class Column:
    name: str
    kind: str             # "number", "date", "text" or "id"
    values: pd.Series     # converted to the column's type; missing and unreadable cells are empty
    score: float = 100.0  # % of cells with no problem


@dataclass
class Report:
    rows: int
    columns: list[Column]
    issues: list[Issue]     # most severe first
    score: float            # % of rows with no problem
    layout: str = "records"                 # "records", "statement" (like a P&L) or "text"
    notes: list[str] = field(default_factory=list)
    statement: Statement | None = None      # set when layout is "statement"
    formulas: dict[str, list[str]] = field(default_factory=dict)   # e.g. revenue -> [units, unit_price]


class _Checker:
    def __init__(self, table: Table, today: pd.Timestamp):
        self.table, self.df, self.today = table, table.df, today
        self.issues: list[Issue] = []
        self.columns: dict[str, Column] = {}
        self.bad: dict[str | None, set[int]] = defaultdict(set)   # column -> rows with a problem in it
        self.rules: dict[str, list[str]] = {}

    def add(self, check: str, column: str | None, severity: str, rows, message: str, suggestion: str,
            replacements: dict[str, str] | None = None) -> None:
        rows = [int(r) for r in rows]
        if not rows:
            return
        self.issues.append(Issue(check, column, severity, rows, message, suggestion, replacements or {}))
        if severity != "info":
            self.bad[column].update(rows)

    def run(self) -> Report:
        duplicates = self.exact_duplicates()
        for name in self.df.columns:
            self.check_column(name, duplicates)
        self.extremes()
        self.formulas()
        self.issues.sort(key=lambda i: (SEVERITIES.index(i.severity), -i.count))
        rows = len(self.df)
        for name, column in self.columns.items():
            column.score = round(100 * (1 - len(self.bad[name]) / rows), 1)
        all_bad = set().union(*self.bad.values())
        return Report(rows, list(self.columns.values()), self.issues, round(100 * (1 - len(all_bad) / rows), 1),
                      formulas=self.rules)

    # --- Whole rows ---

    def exact_duplicates(self) -> pd.Series:
        mask = self.df.astype(str).duplicated()
        unique = self.df[~mask]
        if any(_is_id(c, unique[c].dropna()) and _is_unique_key(unique[c].dropna()) for c in self.df.columns):
            self.add("duplicate_rows", None, "high", self.df.index[mask],
                     "Exact copies of an earlier row, so totals count them twice.", "Remove the copies.")
        elif len(self.df.columns) > 1:   # without an ID, two identical rows may be two real events
            self.add("duplicate_rows", None, "low", self.df.index[mask],
                     "Identical to an earlier row. There's no ID column to tell whether they're copies.",
                     "Check whether repeats are possible here before removing any.")
        return mask

    # --- One column at a time ---

    def check_column(self, name: str, duplicates: pd.Series) -> None:
        raw = self.df[name]
        blank = raw.isna()
        placeholder = raw.map(lambda v: isinstance(v, str) and v.strip().lower() in config.PLACEHOLDERS)
        self.missing(name, blank, placeholder)
        present = raw[~blank & ~placeholder]
        if present.empty:
            self.columns[name] = Column(name, "text", raw.where(~placeholder))
            return

        numbers, was_text = to_numbers(present, self.table.typed)
        dates, styles = to_dates(present)
        if _is_id(name, present):
            kind, values = "id", present
            self.repeated_ids(name, present, duplicates)
        elif styles.notna().mean() >= config.KIND_THRESHOLD:
            kind, values = "date", dates
            self.dates(name, present, dates, styles)
        elif numbers.notna().mean() >= config.KIND_THRESHOLD:
            kind, values = "number", numbers
            self.numbers(name, present, numbers, was_text)
        else:
            kind, values = "text", present.astype(str)
            self.spelling(name, values)
        if len(self.df) > 1 and present.astype(str).nunique() == 1 and not blank.any():
            self.add("constant", name, "info", raw.index,
                     f"Every row says '{present.iloc[0]}'.", "Nothing to fix; it just can't explain any differences.")
        self.columns[name] = Column(name, kind, values.reindex(raw.index))

    def missing(self, name: str, blank: pd.Series, placeholder: pd.Series) -> None:
        share = (blank | placeholder).mean()
        severity = "high" if share > 0.3 else "medium" if share > 0.05 else "low"
        self.add("missing", name, severity, blank.index[blank], f"Empty cells ({blank.mean():.1%} of rows).",
                 "Fill them in from the source, or leave them out of averages. Don't replace them with 0.")
        examples = _examples(self.df.loc[placeholder, name])
        self.add("placeholder", name, severity, placeholder.index[placeholder],
                 f"Missing values written as text: {examples}.", "Treat them as missing.")

    def repeated_ids(self, name: str, present: pd.Series, duplicates: pd.Series) -> None:
        if not _is_unique_key(present):
            return   # e.g. customer_id in a sales table: repeats are normal
        distinct = present[~duplicates.loc[present.index]]
        mask = distinct.astype(str).duplicated()
        self.add("repeated_id", name, "high", distinct.index[mask],
                 f"Same ID as an earlier row with different details: {_examples(distinct[mask])}.",
                 "Check which row is right, or whether one needs a new ID.")

    def dates(self, name: str, present: pd.Series, dates: pd.Series, styles: pd.Series) -> None:
        impossible = styles.notna() & dates.isna()
        self.add("impossible_date", name, "high", present.index[impossible],
                 f"Dates that don't exist: {_examples(present[impossible])}.", "Correct them from the source.")
        self.add("not_a_date", name, "medium", present.index[styles.isna()],
                 f"Not a date: {_examples(present[styles.isna()])}.", "Correct them, or treat them as missing.")
        future = dates > self.today
        self.add("future_date", name, "medium", present.index[future],
                 f"Later than today: {_examples(present[future])}.",
                 "Fine for plans and due dates. Otherwise it's probably a typo in the year.")

        valid = styles[dates.notna()]
        counts = valid.value_counts()
        for style in counts.index[1:]:
            rows = valid.index[valid == style]
            self.add("date_format", name, "medium", rows,
                     f"Written as {style}, while most are {counts.index[0]}: {_examples(present[rows])}.",
                     f"Convert them to {counts.index[0]}.")
        numeric = valid.index[valid == "DD/MM/YYYY"]
        if len(numeric) and day_first(present[numeric]) is None:
            self.add("ambiguous_date", name, "high", numeric,
                     f"Day and month can't be told apart reliably: {_examples(present[numeric])}. Read as day first.",
                     "Confirm the order with whoever made the file.")

    def numbers(self, name: str, present: pd.Series, numbers: pd.Series, was_text: pd.Series) -> None:
        self.add("number_as_text", name, "medium", present.index[was_text],
                 f"Numbers stored as text: {_examples(present[was_text])}.", "Convert them to plain numbers.")
        unreadable = numbers.isna()
        self.add("not_a_number", name, "medium", present.index[unreadable],
                 f"Not a number: {_examples(present[unreadable])}.", "Correct them, or treat them as missing.")
        negative = numbers < 0
        if negative.mean() < config.RARE:
            self.add("negative", name, "high", present.index[negative],
                     f"Negative, while almost all others are positive: {_examples(present[negative])}.",
                     "Check if these are returns or refunds. If not, the sign is a typo.")
        if re.search(r"%|pct|percent", name, re.IGNORECASE):
            over = numbers > 100
            if over.mean() < config.RARE:
                self.add("over_100_percent", name, "high", present.index[over],
                         f"Above 100%: {_examples(present[over])}.", "Correct them from the source.")
        self.off_scale(name, present, numbers)

    def off_scale(self, name: str, present: pd.Series, numbers: pd.Series) -> None:
        """A rating of 9 when the rest of the column is 1 to 5. Only for columns named like a rating, and only when
        nearly all values fit a common scale, so a 0-100 test score or a count is never judged by a 5-point scale."""
        if not re.search(r"rating|stars|score|satisfaction", name, re.IGNORECASE):
            return
        values = numbers.dropna()
        for top in (5, 10):
            inside = values[(values >= 0) & (values <= top)]
            # the scale must really be in use: mostly inside it, and reaching at least its upper half
            if len(inside) >= 20 and len(inside) / len(values) >= 1 - config.RARE and inside.max() > top / 2:
                over = numbers > top
                self.add("off_scale", name, "high", present.index[over],
                         f"Above the {0 if inside.min() == 0 else 1} to {top} scale the rest of the column uses: "
                         f"{_examples(present[over])}.", "Correct them from the source.")
                return

    def spelling(self, name: str, values: pd.Series) -> None:
        """Group spellings that mean the same thing; the most common one is taken as correct."""
        counts = values.value_counts()
        groups: dict[str, list[str]] = defaultdict(list)
        for value in counts.index:           # most common first
            groups[_spelling_key(value)].append(value)
        for key in list(groups):             # 'United Arab Emirates' joins 'UAE'
            words = re.findall(r"\w+", groups.get(key, [""])[0])
            initials = "".join(w[0] for w in words).lower()
            if len(words) >= 3 and initials != key and initials in groups:
                groups[initials] = sorted(groups[initials] + groups.pop(key), key=counts.get, reverse=True)

        rows, fixes = [], {}
        for spellings in groups.values():
            variants = spellings[1:] or ([spellings[0]] if spellings[0] != spellings[0].strip() else [])
            for variant in variants:
                rows += values.index[values == variant].tolist()
                fixes[variant] = spellings[0].strip()
        pairs = [f"{wrong!r} → {right!r}" for wrong, right in fixes.items()]
        self.add("spelling", name, "medium", sorted(rows),
                 f"The same value written in different ways: {_join(pairs)}.", "Use one spelling for each value.", fixes)
        self.typos(name, values, [(s[0], sum(int(counts[v]) for v in s)) for s in groups.values()])

    def typos(self, name: str, values: pd.Series, spellings: list[tuple[str, int]]) -> None:
        """A rare value that looks almost like a common one. A guess, so it has its own, softer message."""
        if len(spellings) > 200:
            return   # names and free text: too many lookalikes to be useful
        rows, pairs = [], []
        for (common, n), (rare, m) in itertools.permutations(spellings, 2):
            if m * 10 <= n and len(rare) >= 5 and not re.search(r"\d", common + rare) \
                    and SequenceMatcher(None, common.lower(), rare.lower()).ratio() >= 0.85:
                rows += values.index[values == rare].tolist()
                pairs.append(f"{rare!r} (like {common!r})")
        self.add("possible_typo", name, "low", sorted(set(rows)), f"Rare values close to a common one: {_join(pairs)}.",
                 "Check whether they're typos. They may be genuinely different.")

    # --- Comparing columns ---

    def numeric_columns(self) -> dict[str, pd.Series]:
        """Number columns, without cells already reported as wrong (so one mistake isn't reported twice)."""
        wrong = ("negative", "over_100_percent", "off_scale", "decimal_slip")
        skip = {(i.column, r) for i in self.issues if i.check in wrong for r in i.rows}
        return {n: c.values.mask([(n, r) in skip for r in c.values.index])
                for n, c in self.columns.items() if c.kind == "number" and c.values.nunique() > 1}

    def extremes(self) -> None:
        """Values far above what's typical for the same kind of row (900 boxes, when orders are about 60).

        Comparing within a group matters: a price of 1,600 is normal for a desk, not for a box of paper.
        """
        groupings = {n: c.values.map(_spelling_key, na_action="ignore") for n, c in self.columns.items()
                     if c.kind == "text" and 2 <= c.values.nunique() <= 50}
        for name, numbers in self.numeric_columns().items():
            positive = numbers[numbers > 0]
            if len(positive) < 30:
                continue
            logs = np.log(positive)
            group, typical = None, pd.Series(logs.median(), index=logs.index)
            for candidate, labels in groupings.items():   # keep the grouping that explains the column best
                medians = logs.groupby(labels.reindex(logs.index)).transform("median").fillna(logs.median())
                if (logs - medians).abs().sum() < 0.9 * (logs - typical).abs().sum():
                    group, typical = candidate, medians
            ratio = np.exp(logs - typical)
            extreme = ratio[ratio >= config.EXTREME_RATIO]
            if len(extreme) / len(positive) > config.EXTREME_MAX_SHARE:
                continue
            # Exactly 10, 100 or 1000 times the usual value looks like a slipped decimal point
            slip = extreme.map(lambda r: any(abs(r / p - 1) < 0.005 for p in (10, 100, 1000)))
            same = f" for the same {group}" if group else ""
            slips, others = extreme.index[slip.astype(bool)], extreme.index[~slip.astype(bool)]
            self.add("decimal_slip", name, "high", slips,
                     f"Exactly 10, 100 or 1,000 times the usual value{same}: {_examples(numbers[slips])}.",
                     "Probably a missing decimal point. Check against the source.")
            self.add("extreme", name, "low", others,
                     f"At least {config.EXTREME_RATIO} times the usual value{same}: {_examples(numbers[others])}.",
                     "Check it, but don't delete it automatically: it may be a real, unusual case.")

    def formulas(self) -> None:
        """Discover rules like revenue = units x unit_price, then report the rows that break them."""
        numbers = self.numeric_columns()
        if not 3 <= len(numbers) <= 15:
            return
        data = pd.DataFrame(numbers)
        sample = data.dropna().sample(min(500, len(data.dropna())), random_state=0)
        if len(sample) < 20:
            return
        for target in data.columns:
            rule = self._find_rule(sample, target)
            if not rule:
                continue
            text, inputs, compute = rule
            self.rules[target] = inputs
            expected, actual = compute(data), data[target]
            broken = actual.index[(expected - actual).abs() > _tolerance(actual)]
            self.add("formula", target, "high", broken,
                     f"Doesn't match {text}, although {target} does everywhere else.",
                     "Recalculate it, or check which of the numbers is wrong.")

    @staticmethod
    def _find_rule(sample: pd.DataFrame, target: str):
        others = [c for c in sample.columns if c != target]
        percents = [c for c in others if re.search(r"%|pct|percent|discount", c, re.IGNORECASE)]
        rules = []
        for a, b in itertools.combinations(others, 2):
            rules.append((f"{a} × {b}", [a, b], lambda d, a=a, b=b: d[a] * d[b]))
            rules.append((f"{a} + {b}", [a, b], lambda d, a=a, b=b: d[a] + d[b]))
            rules.append((f"{a} − {b}", [a, b], lambda d, a=a, b=b: d[a] - d[b]))
            rules.append((f"{b} − {a}", [a, b], lambda d, a=a, b=b: d[b] - d[a]))
            for c in percents:
                if c not in (a, b):
                    rules.append((f"{a} × {b} × (1 − {c}/100)", [a, b, c],
                                  lambda d, a=a, b=b, c=c: d[a] * d[b] * (1 - d[c] / 100)))
        actual = sample[target]
        for text, inputs, compute in rules:
            if ((compute(sample) - actual).abs() <= _tolerance(actual)).mean() >= config.FORMULA_SHARE:
                return text, inputs, compute
        return None


def check_quality(table: Table, today: pd.Timestamp | None = None) -> Report:
    """Run the checks that suit the table's layout."""
    statement = read_statement(table)
    if statement:
        return _check_statement(table, statement)
    report = _Checker(table, today or pd.Timestamp.now()).run()
    if _is_text_page(report):
        return Report(report.rows, report.columns, [], 100.0, "text",
                      ["This sheet is mostly text, not a table of data, so there's nothing to check or analyse."])
    return report


def _is_text_page(report: Report) -> bool:
    """A page of notes: few rows, only text, hardly anything repeated, and long sentences."""
    cells = [c.values.dropna().astype(str) for c in report.columns]
    cells = [c for c in cells if len(c)]
    return (report.rows < 100 and all(c.kind == "text" for c in report.columns) and bool(cells)
            and all(c.nunique() / len(c) > 0.6 for c in cells) and max(c.str.len().mean() for c in cells) > 25)


def _check_statement(table: Table, s: Statement) -> Report:
    """Checks for a P&L-style sheet. Headings, indents and empty notes are normal there."""
    issues: list[Issue] = []

    def add(check, column, severity, rows, message, suggestion):
        if len(rows):
            issues.append(Issue(check, column, severity, [int(r) for r in rows], message, suggestion))

    for period in s.periods:
        raw, numbers = s.raw[period], s.lines[period]
        error = raw.map(lambda v: isinstance(v, str) and EXCEL_ERROR.fullmatch(v.strip()) is not None)
        add("excel_error", period, "high", raw.index[error],
            f"Excel errors: {_examples(raw[error])}.", "Fix the formula in Excel.")
        words = raw.notna() & numbers.isna() & ~error
        add("not_a_number", period, "medium", raw.index[words],
            f"Not a number: {_examples(raw[words])}.", "Correct them, or treat them as missing.")
        text = s.was_text[period]
        add("number_as_text", period, "medium", raw.index[text],
            f"Numbers stored as text: {_examples(raw[text])}.", "Convert them to plain numbers, or Excel won't add them up.")
    gaps = s.raw.index[s.raw.isna().any(axis=1)]
    add("gap", None, "low", gaps, f"Filled in for some periods only: {_join([s.lines.at[r, 'item'] for r in gaps], 3)}.",
        "Fill in the empty periods, or confirm they don't apply.")

    for row in s.lines.index:
        parts = lines_above(s.lines, row, s.total_of)
        if not TOTAL.match(s.lines.at[row, "item"]) or row in s.total_of or len(parts) < 2:
            continue
        correct = adds_up(s.lines, s.periods, row, parts)
        nonzero = s.lines.loc[row, s.periods].astype(float) != 0
        if (correct & nonzero).sum() >= 2:   # right elsewhere, so this is the same total with a mistake in it
            wrong = ", ".join(correct.index[~correct])
            add("wrong_total", wrong, "high", [row],
                f"{s.lines.at[row, 'item']} isn't the sum of the lines above it in {wrong}, but it is in the other periods.",
                "Check the formula, or whether a number was typed over.")
        else:
            add("unconfirmed_total", None, "low", [row],
                f"{s.lines.at[row, 'item']} isn't the sum of the lines above it.",
                "It may add up other lines. Check the formula.")

    issues.sort(key=lambda i: (SEVERITIES.index(i.severity), -i.count))
    notes = ["Report-style sheet: headings, indents and notes were treated as layout, not as data problems."]
    if s.total_of:
        notes.append(f"{len(s.total_of)} total(s) checked: they equal the sum of their parts in every period.")
    if s.skipped_text_rows:
        notes.append(f"{s.skipped_text_rows} row(s) with words instead of numbers were left out.")
    bad = {r for i in issues for r in i.rows}
    columns = [Column(p, "number", s.lines[p],
                      round(100 * (1 - len({r for i in issues if i.column == p for r in i.rows}) / len(s.lines)), 1))
               for p in s.periods]
    return Report(len(s.lines), columns, issues, round(100 * (1 - len(bad) / len(s.lines)), 1), "statement", notes, s)


# --- Helpers ------------------------------------------------------------------

def _tolerance(values: pd.Series) -> pd.Series:
    return (values.abs() * 0.0005).clip(lower=0.02)   # allow for rounding


def _is_unique_key(present: pd.Series) -> bool:
    return len(present) >= 5 and present.astype(str).nunique() / len(present) > 0.95


def _is_id(name: str, present: pd.Series) -> bool:
    """Named like an ID (order_id, Invoice No, productCode)? '_number' only counts if nearly every value differs."""
    last = re.findall(r"[A-Z]?[a-z]+|[A-Z]+|\d+", name)[-1:]
    last = last[0].lower() if last else ""
    return last in {"id", "code", "ref", "sku"} or (last in {"no", "number"} and _is_unique_key(present))


def _spelling_key(value: str) -> str:
    """'U.A.E.', 'uae ' and 'UAE' all become 'uae'. A dot between digits stays, so 1.5 isn't 15."""
    text = " ".join(value.casefold().split())
    for names in config.ALIASES:
        if re.sub(r"[^\w ]", "", text) in names:
            return min(names, key=len)
    return re.sub(r"(?<!\d)\.|\.(?!\d)|[^\w.+#]|_", "", text) or text


def _join(items: list[str], limit: int = 6) -> str:
    return ", ".join(items[:limit]) + (f" and {len(items) - limit} more" if len(items) > limit else "")


def _examples(values: pd.Series, limit: int = 3) -> str:
    unique = [f"{v:,.10g}" if isinstance(v, float) else str(v) for v in values.unique()[:limit]]
    return ", ".join(unique) + (", …" if values.nunique() > limit else "")


def print_report(table: Table, report: Report) -> None:
    kinds = {"records": "raw data", "statement": "report-style sheet", "text": "text page"}
    print(f"{table.source}{f' [{table.sheet}]' if table.sheet else ''} ({kinds[report.layout]}): "
          f"{report.rows:,} rows, {len(report.columns)} columns. {report.score}% of rows have no problem.")
    for note in table.notes + report.notes:
        print(f"  note: {note}")
    if report.layout == "text":
        return
    print("\nColumns")
    for c in report.columns:
        print(f"  {c.name:24.24} {c.kind:7} {c.score:5.1f}% clean")
    print(f"\nProblems ({sum(i.severity != 'info' for i in report.issues)})")
    for i in report.issues:
        rows = ", ".join(map(str, i.rows[:5])) + (", …" if i.count > 5 else "")
        print(f"  [{i.severity}] {i.column or 'whole rows'} · {i.count} row(s): {i.message}")
        print(f"      fix: {i.suggestion}" + (f"  (rows {rows})" if i.severity != "info" else ""))


def main() -> None:
    parser = argparse.ArgumentParser(description="Check the quality of a CSV or Excel file")
    parser.add_argument("path")
    parser.add_argument("--sheet", help="Excel sheet name (default: the first)")
    args = parser.parse_args()
    try:
        table = load_table(args.path, args.sheet)
    except LoadError as e:
        sys.exit(f"Error: {e}")
    print_report(table, check_quality(table))


if __name__ == "__main__":
    main()
