"""Exploratory analysis: describe the data and find patterns. No AI: every number is computed here.

Each Finding carries its numbers in `facts`. In Phase 4 the AI may only write about these facts.

Run:  .venv/bin/python -m analyst.eda samples/sales_orders.csv [--sheet NAME] [--measure COLUMN]
      prints the findings and writes an interactive report with charts to reports/
"""

import argparse
import re
import sys
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

import config
from analyst.clean import Cleaned, clean
from analyst.layout import Statement
from analyst.loader import LoadError, load_table
from analyst.quality import Report, check_quality

# Column names that suggest the main number to analyse, best first
MEASURE_WORDS = ["revenue", "sales", "turnover", "income", "profit", "amount", "total", "spend", "cost", "value"]
# Adding these up makes no sense (the sum of all ratings means nothing), so they're averaged
AVERAGE_WORDS = r"price|rating|score|pct|percent|%|rate|ratio|margin|days|hours|age|avg|average|year|temperature"


@dataclass
class Finding:
    kind: str             # "growth", "season", "shift", "group", "relationship", "outlier", "mix"
    title: str            # one sentence with the main number
    detail: str           # how it was measured, and what to be careful about
    facts: dict = field(default_factory=dict)


@dataclass
class Analysis:
    findings: list[Finding]
    summary: pd.DataFrame            # one row per number column (records) or per line item (statement)
    unit: str = ""                   # currency, if known
    measure: str | None = None       # the main number, e.g. revenue
    date: str | None = None
    categories: list[str] = field(default_factory=list)
    monthly: pd.DataFrame | None = None     # columns "rows" and, if there is one, the measure


def analyse(cleaned: Cleaned, measure: str | None = None) -> Analysis:
    """Analyse cleaned raw data."""
    return _Explorer(cleaned, measure).run()


class _Explorer:
    def __init__(self, cleaned: Cleaned, measure: str | None):
        self.df, self.report = cleaned.df, cleaned.report
        self.kinds = {c.name: c.kind for c in self.report.columns}
        self.numbers = [c for c, k in self.kinds.items() if k == "number" and self.df[c].nunique() > 1]
        self.categories = [c for c, k in self.kinds.items() if k == "text" and 2 <= self.df[c].nunique() <= 30]
        dates = [c for c, k in self.kinds.items() if k == "date"]
        self.date = max(dates, key=lambda c: self.df[c].notna().sum()) if dates else None
        if measure and measure not in self.numbers:
            raise ValueError(f"'{measure}' isn't a number column. Choose from: {', '.join(self.numbers)}")
        self.measure = measure or self.pick_measure()
        self.unit = self.find_unit()
        self.grouping = {n: self.best_grouping(n) for n in self.numbers}   # number -> (category, share explained)

    def run(self) -> Analysis:
        monthly = self.monthly()
        findings = [*self.growth(monthly), *self.season(monthly), *self.shifts(monthly), *self.mix(),
                    *self.relationships(), *self.group_differences(), *self.outliers()]
        return Analysis(findings, self.summary(), self.unit, self.measure, self.date, self.categories, monthly)

    # --- Choosing what to look at ---

    def pick_measure(self) -> str | None:
        totals = [c for c in self.numbers if _is_additive(c)]
        for word in MEASURE_WORDS:
            for c in totals:
                if word in c.lower():
                    return c
        calculated = [c for c in totals if c in self.report.formulas]
        return (calculated or totals or [None])[0]

    def find_unit(self) -> str:
        """The currency: a column that always says the same three-letter code, e.g. AED."""
        for c, kind in self.kinds.items():
            values = self.df[c].dropna().unique()
            if kind == "text" and len(values) == 1 and re.fullmatch(r"[A-Z]{3}", str(values[0])):
                return str(values[0])
        return ""

    def best_grouping(self, number: str) -> tuple[str | None, float]:
        """The category that explains the most of a number's differences, e.g. unit_price -> product.

        Ranks are used instead of the values, so a few huge numbers can't decide the result.
        """
        best = (None, 0.0)
        for category in self.categories:
            pair = self.df[[number, category]].dropna()
            sizes = pair[category].value_counts()
            pair = pair[pair[category].isin(sizes.index[sizes >= 10])]
            if len(pair) < 50 or pair[category].nunique() < 2 or pair[number].nunique() < 2:
                continue
            ranks = pair[number].rank()
            within = ((ranks - ranks.groupby(pair[category]).transform("mean")) ** 2).sum()
            explained = 1 - within / ((ranks - ranks.mean()) ** 2).sum()
            # Chance alone explains about (groups-1)/(rows-1); allow for that
            explained -= (pair[category].nunique() - 1) / (len(pair) - 1)
            if explained > best[1] + 0.01:
                best = (category, float(explained))
        return best

    def summary(self) -> pd.DataFrame:
        table = self.df[self.numbers].agg(["count", "mean", "median", "min", "max"]).T if self.numbers else pd.DataFrame()
        if len(table):
            table["total"] = [self.df[c].sum() if _is_additive(c) else np.nan for c in self.numbers]
        return table

    # --- Over time ---

    def monthly(self) -> pd.DataFrame | None:
        """Rows and measure per month. A last month that clearly isn't finished is left out."""
        if not self.date:
            return None
        dated = self.df.dropna(subset=[self.date])
        if dated.empty:
            return None
        month = dated[self.date].dt.to_period("M")
        table = pd.DataFrame({"rows": dated.groupby(month).size()})
        if self.measure:
            table[self.measure] = dated.groupby(month)[self.measure].sum()
        table = table.reindex(pd.period_range(month.min(), month.max(), freq="M"), fill_value=0)
        last = dated[self.date].max()
        if len(table) > 3 and last.day < last.days_in_month - 5:
            table = table.iloc[:-1]
        return table if 3 <= len(table) <= 600 else None

    def growth(self, monthly: pd.DataFrame | None) -> list[Finding]:
        if monthly is None or len(monthly) < 24:
            return []   # with less than two years, a season can look like growth
        column = self.measure or "rows"
        new, old = monthly.iloc[-12:], monthly.iloc[-24:-12]
        if old[column].sum() <= 0 or old["rows"].sum() == 0:
            return []
        change = new[column].sum() / old[column].sum() - 1
        rows_change = new["rows"].sum() / old["rows"].sum() - 1
        now, before = _span(new.index), _span(old.index)
        facts = {"now": now, "before": before, "total_now": _num(new[column].sum()),
                 "total_before": _num(old[column].sum()), "change_pct": _pct(change), "rows_change_pct": _pct(rows_change)}
        detail = f"{self.money(old[column].sum())} → {self.money(new[column].sum())}."
        if self.measure:
            each = (1 + change) / (1 + rows_change) - 1
            facts["average_per_row_change_pct"] = _pct(each)
            more = f"{abs(rows_change):.0%} {'more' if rows_change > 0 else 'fewer'} rows" if abs(rows_change) >= 0.01 \
                else "about the same number of rows"
            average = f"{'rose' if each > 0 else 'fell'} {abs(each):.0%}" if abs(each) >= 0.01 else "barely changed"
            detail += f" There were {more}, and the average per row {average}."
        name = self.measure or "The number of rows"
        verb = "rose" if change > 0 else "fell"
        title = f"{name} {verb} {abs(change):.0%} in {now} compared with {before}" if abs(change) >= 0.02 \
            else f"{name} was flat in {now} compared with {before}"
        return [Finding("growth", title, detail, facts)]

    def season(self, monthly: pd.DataFrame | None) -> list[Finding]:
        """A quarter that beats the quarters on both sides of it, every year.

        Comparing with its neighbours matters: in a growing business the last quarter is always the biggest.
        """
        if monthly is None:
            return []
        quarters = monthly["rows"].groupby(monthly.index.asfreq("Q")).agg(["sum", "size"])
        rows = quarters.loc[quarters["size"] == 3, "sum"]
        found = []
        for q in range(1, 5):
            lifts, z = [], []
            for period in rows.index[rows.index.quarter == q]:
                sides = [rows[p] for p in (period - 1, period + 1) if p in rows.index]
                if sides and np.mean(sides) > 0:
                    lifts.append(rows[period] / np.mean(sides) - 1)
                    z.append((rows[period] - np.mean(sides)) / np.sqrt(rows[period] + np.mean(sides) / len(sides)))
            if len(lifts) >= 2 and (min(lifts) > 0.1 or max(lifts) < -0.1) and abs(sum(z)) / np.sqrt(len(z)) >= config.SEASON_MIN_Z:
                found.append((q, float(np.mean(lifts)), len(lifts)))
        if not found:
            return []
        q, lift, years = max(found, key=lambda f: abs(f[1]))
        return [Finding("season", f"Q{q} is the {'peak' if lift > 0 else 'low point'}: about {abs(lift):.0%} "
                        f"{'more' if lift > 0 else 'fewer'} rows than the quarters around it, in each of {years} years",
                        "Compared with neighbouring quarters, so steady growth isn't mistaken for a season."
                        + (" Two years is the minimum for this; more would make it surer." if years == 2 else ""),
                        {"quarter": q, "difference_pct": _pct(lift), "years": years})]

    def shifts(self, monthly: pd.DataFrame | None) -> list[Finding]:
        """Groups whose share of all rows jumped or dropped at some month, e.g. one region losing orders."""
        if monthly is None or len(monthly) < 9:
            return []
        dated = self.df.dropna(subset=[self.date])
        month = dated[self.date].dt.to_period("M")
        candidates = []
        for category in self.categories:
            counts = pd.crosstab(month, dated[category]).reindex(monthly.index, fill_value=0)
            total = counts.sum(axis=1)
            for level in counts.columns:
                best = None
                for split in range(3, len(counts) - 2):   # at least three months on each side
                    a, b = counts[level].iloc[:split].sum(), counts[level].iloc[split:].sum()
                    n, m = total.iloc[:split].sum(), total.iloc[split:].sum()
                    if min(n, m) < 30 or a + b < 30 or a == 0:
                        continue
                    pooled = (a + b) / (n + m)
                    z = (b / m - a / n) / np.sqrt(pooled * (1 - pooled) * (1 / n + 1 / m)) if pooled < 1 else 0
                    if best is None or abs(z) > abs(best[0]):
                        best = (float(z), split, a / n, b / m, a / split, b / (len(counts) - split))
                if best and abs(best[0]) >= config.MIN_Z and abs(best[3] / best[2] - 1) >= config.MIN_SHIFT:
                    candidates.append((category, level, *best))
        findings = []
        used = set()
        for category, level, z, split, before, after, per_month_before, per_month_after in \
                sorted(candidates, key=lambda c: -abs(c[2])):
            if category in used:
                continue   # when one group drops, the others' shares rise; report only the clearest
            used.add(category)
            start = monthly.index[split]
            findings.append(Finding(
                "shift", f"{level} {'fell' if after < before else 'rose'} from {before:.0%} to {after:.0%} of all rows "
                         f"from about {start.strftime('%B %Y')}",
                f"{level} went from about {per_month_before:.1f} to {per_month_after:.1f} rows a month. "
                "The month is an estimate: it's where the change is clearest.",
                {"column": category, "group": level, "from_month": str(start), "share_before_pct": _pct(before),
                 "share_after_pct": _pct(after), "rows_per_month_before": round(float(per_month_before), 1),
                 "rows_per_month_after": round(float(per_month_after), 1)}))
        return findings

    # --- Between columns ---

    def mix(self) -> list[Finding]:
        if not self.measure or self.df[self.measure].sum() <= 0:
            return []
        findings = []
        for category in self.categories:
            totals = self.df.groupby(category)[self.measure].sum().sort_values(ascending=False)
            share = totals / totals.sum()
            if len(share) > 2 and share.iloc[0] > 1.25 / len(share):
                findings.append(Finding(
                    "mix", f"{share.index[0]} is the largest {category}, with {share.iloc[0]:.0%} of {self.measure}",
                    "Then " + ", ".join(f"{n} ({s:.0%})" for n, s in share.iloc[1:4].items()) + ".",
                    {"column": category, "shares_pct": {str(n): _pct(s) for n, s in share.head(8).items()}}))
        return findings

    def relationships(self) -> list[Finding]:
        """Numbers that rise and fall together, compared within the same group.

        Without that, order size and discount look unrelated here, because a box of paper and a desk
        are ordered in very different amounts whatever the discount is.
        """
        findings = []
        for i, a in enumerate(self.numbers):
            for b in self.numbers[i + 1:]:
                if any({a, b} <= {target, *inputs} and target in (a, b) for target, inputs in self.report.formulas.items()):
                    continue   # one is calculated from the other, so of course they're related
                group, explained = max(self.grouping[a], self.grouping[b], key=lambda g: g[1])
                pair = self.df[[a, b] + ([group] if group else [])].dropna()
                x, y = pair[a], pair[b]
                if group and explained >= config.MIN_GROUP_EFFECT:
                    x, y = (s.groupby(pair[group]).rank(pct=True) for s in (x, y))
                    keep = (pair.groupby(group)[a].transform("nunique") > 1) & (pair.groupby(group)[b].transform("nunique") > 1)
                    x, y = x[keep], y[keep]
                else:
                    group, x, y = None, x.rank(), y.rank()
                if len(x) < 30 or x.nunique() < 2 or y.nunique() < 2:
                    continue
                r = float(x.corr(y))
                if abs(r) < config.MIN_CORRELATION or abs(r) * np.sqrt(len(x)) < config.MIN_Z:
                    continue
                low, high = self.ends(pair, a, b, group)
                within = f", comparing rows with the same {group}" if group else ""
                findings.append(Finding(
                    "relationship", f"{b} tends to {'rise' if r > 0 else 'fall'} with {a}",
                    f"A {'strong' if abs(r) >= 0.5 else 'moderate'} link (correlation {r:+.2f}){within}. "
                    f"In the fifth of rows with the lowest {a}, {b} averages {_short(low)}; in the fifth with the highest, "
                    f"{_short(high)}. They move together, but that doesn't prove one causes the other.",
                    {"columns": [a, b], "correlation": round(r, 2), "within": group,
                     "average_at_low_end": _num(low), "average_at_high_end": _num(high)}))
        return sorted(findings, key=lambda f: -abs(f.facts["correlation"]))

    @staticmethod
    def ends(pair: pd.DataFrame, a: str, b: str, group: str | None) -> tuple[float, float]:
        """Average b in the lowest and highest fifth of a. With a group, each group counts the same in both."""
        rank = pair.groupby(group)[a].rank(pct=True) if group else pair[a].rank(pct=True)
        low, high = pair[rank <= max(0.2, rank.min())], pair[rank >= min(0.8, rank.max())]
        if group:
            means = pd.concat([low.groupby(group)[b].mean(), high.groupby(group)[b].mean()], axis=1).dropna()
            if len(means):
                return float(means.iloc[:, 0].mean()), float(means.iloc[:, 1].mean())
        return float(low[b].mean()), float(high[b].mean())

    def group_differences(self) -> list[Finding]:
        findings = []
        for number, (category, explained) in self.grouping.items():
            if category is None or explained < config.MIN_GROUP_EFFECT or number == self.measure:
                continue
            averages = self.df.groupby(category)[number].mean().sort_values()
            low, high = averages.index[0], averages.index[-1]
            fixed = (self.df.groupby(category)[number].nunique() <= 1).all()
            findings.append(Finding(
                "group", f"{number} by {category}: highest for {high} ({_short(averages.iloc[-1])} on average), "
                         f"lowest for {low} ({_short(averages.iloc[0])})",
                f"Every {category} has one fixed value." if fixed else
                f"{category} explains about {explained:.0%} of the differences in {number}.",
                {"number": number, "column": category, "explained_pct": _pct(explained),
                 "averages": {str(k): _num(v) for k, v in averages.items()}}))
        return sorted(findings, key=lambda f: -f.facts["explained_pct"])

    def outliers(self) -> list[Finding]:
        """Values far from what's typical for the same group.

        They must stand out both in size and in ratio. Ratio alone would flag every value close to zero,
        and size alone would flag the large end of any skewed column, such as order amounts.
        """
        rows: dict[int, list[str]] = {}
        for number in self.numbers:
            values = self.df[number].dropna()
            if len(values) < 30 or values.nunique() < 10:
                continue
            category, explained = self.grouping[number]
            labels = self.df.loc[values.index, category] if category and explained >= config.MIN_GROUP_EFFECT else None
            extreme = _far_from_typical(values, labels)
            if (values >= 0).all():
                positive = values[values > 0]
                by_ratio = _far_from_typical(np.log(positive), labels.loc[positive.index] if labels is not None else None)
                extreme &= by_ratio.reindex(values.index, fill_value=False)
            found = values.index[extreme]
            if len(found) <= max(1, len(values) * config.EXTREME_MAX_SHARE):
                typical = values.groupby(labels).transform("median") if labels is not None else pd.Series(values.median(), values.index)
                of = f" for this {category}" if labels is not None else ""
                for row in found:
                    rows.setdefault(int(row), []).append(f"{number} is {_short(values[row])} (typical{of}: {_short(typical[row])})")
        if not rows:
            return []
        shown = [f"row {r}: " + ", ".join(text) for r, text in list(rows.items())[:5]]
        return [Finding("outlier", f"{len(rows)} unusual {'row' if len(rows) == 1 else 'rows'} to check", "; ".join(shown)
                        + ". Unusual isn't the same as wrong, so nothing was removed.",
                        {"rows": list(rows), "reasons": {str(r): t for r, t in rows.items()}})]

    def money(self, value: float) -> str:
        return f"{self.unit} {_short(value)}".strip() if self.measure else _short(value)


# --- Report-style sheets --------------------------------------------------------

KEY_LINES = re.compile(r"ebitda|profit|net income|cash|^total\b", re.IGNORECASE)


def analyse_statement(s: Statement) -> Analysis:
    """Growth, turning points and mix for a P&L-style sheet."""
    lines, periods = s.lines, s.periods
    first, last = periods[0], periods[-1]
    growth, turning, rates = [], [], []
    seen = set()
    parts = {r for rows in s.total_of.values() for r in rows}
    for row, line in lines.iterrows():
        item, start, end = line["item"], line[first], line[last]
        if item in seen or pd.isna(start) or pd.isna(end):
            continue
        is_key = row in s.total_of or (KEY_LINES.search(item) and row not in parts)
        if not is_key and s.total_of:
            continue   # with totals available, single lines would only add noise
        seen.add(item)
        facts = {"item": item, "values": {p: _num(line[p]) for p in periods}}
        if line["percent"]:
            if abs(end - start) >= 0.01:
                rates.append(Finding("growth", f"{item} went from {start:.1%} to {end:.1%}", f"{first} to {last}.", facts))
        elif start < 0 < end or end < 0 < start:
            when = next(p for p in periods if line[p] * start < 0)
            turning.append(Finding("turning", f"{item} turns {'positive' if end > 0 else 'negative'} in {when}",
                                   " → ".join(f"{p}: {_short(line[p])}" for p in periods) + ".", facts))
        elif start > 0 and end > 0 and abs(end / start - 1) >= 0.02:
            times = end / start
            # e.g. "UAE rises 79% from Q1 to Q4" or "Cost grows to 3.5 times its Q1 level by Q4"
            if times >= 3:
                title = f"{item} grows to {times:,.1f} times its {first} level by {last}"
            else:
                title = f"{item} {'rises' if times >= 1 else 'falls'} {abs(times - 1):.0%} from {first} to {last}"
            growth.append(Finding(
                "growth", title,
                f"{_short(start)} → {_short(end)}.", {**facts, "times": round(float(times), 2)}))
    findings = growth[:6] + turning + rates[:3] + _statement_mix(s)

    table = lines[["section", "item", *periods]].copy()
    table["change"] = [None if pd.isna(a) or pd.isna(b) or a <= 0 or b <= 0 else b / a - 1
                       for a, b in zip(lines[first], lines[last])]
    units = {u for i in lines["item"] for u in re.findall(r"\(([A-Z]{3})\b[^)]*\)", i)}
    return Analysis(findings, table, unit=units.pop() if len(units) == 1 else "")


def _statement_mix(s: Statement) -> list[Finding]:
    """What each confirmed total is made of, and how that changes."""
    findings, seen = [], set()
    for row, parts in s.total_of.items():
        values, total = s.lines.loc[parts, s.periods], s.lines.loc[row, s.periods].astype(float)
        name = s.lines.at[row, "item"]
        usable = [p for p in s.periods if total[p] > 0 and (values[p] >= 0).all()]
        if name in seen or not usable:
            continue
        seen.add(name)
        share = values[usable].div(total[usable])
        share.index = s.lines.loc[parts, "item"]
        start, end = usable[0], usable[-1]
        top = share[end].idxmax()
        detail = "Then " + ", ".join(f"{n} ({v:.0%})" for n, v in share[end].drop(top).nlargest(2).items()) + "."
        if start != end:
            move = share[end] - share[start]
            if abs(move).max() >= 0.1:
                mover = abs(move).idxmax()
                detail += f" Biggest change since {start}: {mover}, from {share.at[mover, start]:.0%} to {share.at[mover, end]:.0%}."
        findings.append(Finding("mix", f"{top} makes up {share.at[top, end]:.0%} of {name} in {end}", detail,
                                {"total": name, "period": end, "shares_pct": {n: _pct(v) for n, v in share[end].items()}}))
    return findings


# --- Helpers --------------------------------------------------------------------

def _far_from_typical(values: pd.Series, labels: pd.Series | None) -> pd.Series:
    """True where a value is more than OUTLIER_Z robust standard deviations from its group's median."""
    difference = values - (values.groupby(labels).transform("median") if labels is not None else values.median())
    size = difference.abs()
    # The median of the distances, because outliers would inflate an ordinary standard deviation and hide themselves
    spread = 1.4826 * (size.groupby(labels).transform("median") if labels is not None else size.median())
    return (size > config.OUTLIER_Z * spread) & (spread > 0)


def _is_additive(name: str) -> bool:
    return re.search(rf"(^|[^a-z])({AVERAGE_WORDS})([^a-z]|$)", name.lower().replace("_", " ")) is None


def _span(months: pd.PeriodIndex) -> str:
    if months[0].month == 1 and months[-1].month == 12:
        return str(months[0].year)
    return f"{months[0].strftime('%b %Y')}–{months[-1].strftime('%b %Y')}"


def _num(value) -> float | None:
    return None if pd.isna(value) else round(float(value), 2)


def _pct(value) -> float:
    return round(float(value) * 100, 1)


def _short(value: float) -> str:
    """4631454 -> '4.63M', 3.456 -> '3.5'"""
    for size, letter in ((1e9, "B"), (1e6, "M"), (1e4, "K")):
        if abs(value) >= size:
            text = f"{value / (1e3 if letter == 'K' else size):.{1 if letter == 'K' else 2}f}"
            return text.removesuffix(".0") + letter  # "420K", not "420.0K"
    return f"{value:,.0f}" if abs(value) >= 100 or float(value).is_integer() else f"{value:.1f}"


def analyse_report(report: Report, measure: str | None = None) -> tuple[Analysis | None, Cleaned | None]:
    """Analyse any checked table. Returns (None, None) for a text page."""
    if report.layout == "text":
        return None, None
    if report.layout == "statement":
        return analyse_statement(report.statement), None
    cleaned = clean(report)
    return analyse(cleaned, measure), cleaned


def main() -> None:
    from analyst.charts import build_charts   # here, because plotly is slow to load and tests of this file don't need it
    from analyst.html_report import write_html

    parser = argparse.ArgumentParser(description="Analyse a CSV or Excel file")
    parser.add_argument("path")
    parser.add_argument("--sheet", help="Excel sheet name (default: the first)")
    parser.add_argument("--measure", help="the main number to analyse (default: chosen from the column names)")
    args = parser.parse_args()
    try:
        table = load_table(args.path, args.sheet)
        report = check_quality(table)
        analysis, cleaned = analyse_report(report, args.measure)
    except (LoadError, ValueError) as e:
        sys.exit(f"Error: {e}")
    if analysis is None:
        sys.exit(report.notes[0])

    print(f"{table.source}{f' [{table.sheet}]' if table.sheet else ''}")
    if cleaned:
        print("\nCleaning (on a copy; your file is unchanged)")
        for c in cleaned.changes:
            print(f"  [{c.action}] {c.column or 'whole rows'} · {len(c.rows)}: {c.what}")
    print("\nFindings")
    for f in analysis.findings:
        print(f"  • {f.title}\n      {f.detail}")
    path = write_html(table, report, analysis, cleaned, build_charts(report, analysis, cleaned))
    print(f"\nCharts: {path}")


if __name__ == "__main__":
    main()
