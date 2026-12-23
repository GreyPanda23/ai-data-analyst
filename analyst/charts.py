"""Interactive charts (plotly) for the findings. Each chart answers one question and comes with its numbers as a table.

Colours are a colour-blind-safe set in a fixed order. One series is always blue; grey means "context".
"""

import re
from dataclasses import dataclass

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio
from plotly.subplots import make_subplots

from analyst.clean import Cleaned
from analyst.eda import KEY_LINES, Analysis, Finding, _short
from analyst.layout import Statement
from analyst.quality import Report

SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
BLUE, GREY = SERIES[0], "#c2c2c2"
INK, INK_2, GRID, AXIS, SURFACE = "#191919", "#666666", "#e7e7e7", "#c2c2c2", "#ffffff"
ON_FILL, ON_YELLOW = "#fefefe", "#0b0b0b"   # labels inside a coloured bar (not SURFACE, so dark mode keeps them light)

# The app has a dark background, so its charts use the same hues stepped for a dark surface. The Word report keeps
# the light colours above. Grey context bars and the axis share one dark step, as they share #c2c2c2 in light mode.
DARK = {SURFACE: "#191919", INK: "#efefef", INK_2: "#9c9c9c", GRID: "#303030", AXIS: "#5a5a5a", ON_YELLOW: ON_FILL,
        **dict(zip(SERIES, ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"]))}
_DARK_PATTERN = re.compile("|".join(re.escape(c) for c in DARK), re.IGNORECASE)
MAX_BARS = 10


@dataclass
class Chart:
    title: str
    figure: go.Figure
    table: pd.DataFrame     # the same numbers, for reading exactly
    finding: Finding | None = None    # the finding it illustrates


def build_charts(report: Report, analysis: Analysis, cleaned: Cleaned | None) -> list[Chart]:
    if report.statement:
        charts = _statement_charts(report.statement, analysis)
    else:
        charts = _record_charts(analysis, cleaned.df)
    return [c for c in charts if len(c.table)]


def _figure(height: int = 320) -> go.Figure:
    return _style(go.Figure(), height)


def for_dark(figure: go.Figure) -> go.Figure:
    """A copy of a chart recoloured for a dark background. Every colour is swapped in one pass, so a colour that was
    just swapped in is never swapped again (the light ink and the dark surface are both #191919)."""
    text = _DARK_PATTERN.sub(lambda m: DARK[m.group(0).lower()], figure.to_json())
    dark = go.Figure(pio.from_json(text))
    # Plotly's default template outlines bars in white: invisible on white, a bright edge on dark. Stacked bars set
    # their own outline (a gap in the surface colour), so only bars without one lose it.
    for trace in dark.data:
        if trace.type == "bar" and trace.marker.line.color is None:
            trace.marker.line.width = 0
    return dark


def _style(figure: go.Figure, height: int) -> go.Figure:
    figure.update_layout(
        height=height, margin=dict(l=8, r=24, t=32, b=8), paper_bgcolor=SURFACE, plot_bgcolor=SURFACE,
        font=dict(family='system-ui, -apple-system, "Segoe UI", sans-serif', size=13, color=INK),
        hoverlabel=dict(bgcolor=SURFACE, bordercolor=AXIS, font=dict(color=INK)), barcornerradius=4, bargap=0.45,
        legend=dict(orientation="h", y=1.02, yanchor="bottom", x=0, font=dict(color=INK_2)), showlegend=False)
    figure.update_xaxes(showgrid=False, linecolor=AXIS, tickfont=dict(color=INK_2), automargin=True,
                        title_font=dict(color=INK_2, size=13))
    figure.update_yaxes(gridcolor=GRID, gridwidth=1, zerolinecolor=AXIS, tickfont=dict(color=INK_2), automargin=True,
                        title_font=dict(color=INK_2, size=13))
    return figure


def _bars(values: pd.Series, name: str) -> go.Figure:
    """Horizontal bars, largest on top, with the value at the end of each bar."""
    values = values[::-1]
    figure = _figure(height=70 + 34 * len(values))
    figure.add_bar(x=values.values, y=[str(i) for i in values.index], orientation="h", marker_color=BLUE, width=0.6,
                   text=[_short(v) for v in values], textposition="outside", cliponaxis=False,
                   hovertemplate="%{y}<br>" + name + ": %{x:,.2~f}<extra></extra>")
    figure.update_xaxes(visible=False)
    figure.update_yaxes(type="category", showgrid=False)
    figure.update_layout(margin_r=72)
    return figure


def _top(values: pd.Series) -> pd.Series:
    """The largest groups, with the rest added together so the total stays right."""
    values = values.sort_values(ascending=False)
    if len(values) <= MAX_BARS:
        return values
    return pd.concat([values.iloc[:MAX_BARS - 1], pd.Series({f"Other ({len(values) - MAX_BARS + 1})": values.iloc[MAX_BARS - 1:].sum()})])


def _reference_line(figure: go.Figure, x, label: str) -> None:
    figure.add_vline(x=x, line=dict(color=INK_2, width=1.5, dash="6px,4px"))
    figure.add_annotation(x=x, y=1, yref="paper", text=label, showarrow=False, xanchor="left", xshift=6,
                          font=dict(color=INK_2, size=12))


# --- Raw data -------------------------------------------------------------------

def _record_charts(a: Analysis, df: pd.DataFrame) -> list[Chart]:
    charts = []
    unit = f" ({a.unit})" if a.unit else ""
    by_kind = {}
    for finding in a.findings:
        by_kind.setdefault(finding.kind, []).append(finding)

    if a.monthly is not None:
        name = a.measure or "rows"
        values = a.monthly[name]
        charts.append(Chart(f"{name}{unit if a.measure else ''} per month", _line(values, name), _table(values, "month"),
                            next(iter(by_kind.get("growth", [])), None)))

    for f in by_kind.get("season", []):
        quarters = a.monthly["rows"].groupby(a.monthly.index.asfreq("Q")).agg(["sum", "size"])
        rows = quarters.loc[quarters["size"] == 3, "sum"]
        figure = _figure()
        figure.add_bar(x=[f"Q{p.quarter} {p.year}" for p in rows.index], y=rows.values, width=0.4,
                       marker_color=[BLUE if p.quarter == f.facts["quarter"] else GREY for p in rows.index],
                       text=[f"{v:,}" if p.quarter == f.facts["quarter"] else "" for p, v in rows.items()],
                       textposition="outside", cliponaxis=False, hovertemplate="%{x}<br>%{y:,} rows<extra></extra>")
        charts.append(Chart(f"Rows per quarter, with Q{f.facts['quarter']} highlighted", figure, _table(rows.rename("rows"), "quarter"), f))

    for f in by_kind.get("shift", []):
        group = df[df[f.facts["column"]] == f.facts["group"]][a.date].dropna().dt.to_period("M")
        values = group.value_counts().reindex(a.monthly.index, fill_value=0).rename("rows")
        figure = _line(values, "rows")
        start = pd.Period(f.facts["from_month"])
        _reference_line(figure, start.to_timestamp(), f"change, {start.strftime('%b %Y')}")
        charts.append(Chart(f"{f.facts['group']}: rows per month", figure, _table(values, "month"), f))

    if a.measure:
        for category in a.categories:
            values = _top(df.groupby(category)[a.measure].sum()).rename(a.measure)
            charts.append(Chart(f"{a.measure}{unit} by {category}", _bars(values, a.measure), _table(values, category),
                                next((f for f in by_kind.get("mix", []) if f.facts["column"] == category), None)))

    for f in by_kind.get("relationship", [])[:4]:
        charts.append(_relationship(df, f))
    for f in [f for f in by_kind.get("group", []) if "fixed" not in f.detail][:4]:
        values = pd.Series(f.facts["averages"]).sort_values(ascending=False).head(MAX_BARS).rename("average")
        charts.append(Chart(f"Average {f.facts['number']} by {f.facts['column']}", _bars(values, "average"),
                            _table(values, f.facts["column"]), f))
    if a.measure:
        charts.append(_distribution(df[a.measure].dropna(), a.measure, unit))
    return charts


def _line(values: pd.Series, name: str) -> go.Figure:
    figure = _figure()
    x = values.index.to_timestamp()
    figure.add_scatter(x=x, y=values.values, mode="lines", line=dict(color=BLUE, width=2, shape="linear"),
                       hovertemplate="%{x|%b %Y}<br>" + name + ": %{y:,.0f}<extra></extra>")
    figure.add_scatter(x=x[-1:], y=values.values[-1:], mode="markers+text", text=[_short(values.iloc[-1])],
                       textposition="top center", cliponaxis=False, hoverinfo="skip",
                       marker=dict(color=BLUE, size=9, line=dict(color=SURFACE, width=2)))
    figure.update_yaxes(rangemode="tozero", tickformat="~s" if values.abs().max() >= 10_000 else ",")
    figure.update_layout(hovermode="x")
    return figure


def _relationship(df: pd.DataFrame, finding) -> Chart:
    """Average of one number at each level of the other."""
    a, b = finding.facts["columns"]
    group = finding.facts["within"]
    if group:
        # The finding's text ranks rows by a within each group (eda.ends), so the chart does exactly the same
        pair = df[[a, b, group]].dropna()
        if len(pair):
            return _relationship_within(pair, a, b, group, finding)
    x, y = (a, b) if df[a].nunique() <= df[b].nunique() else (b, a)
    if re.search(r"rating|score", x, re.IGNORECASE):
        x, y = y, x   # a rating is a result, so it belongs on the vertical axis
    pair = df[[x, y]].dropna()
    parts = max(2, min(10, len(pair) // 8))      # enough rows behind every point
    levels = pair[x] if pair[x].nunique() <= 12 else \
        pd.cut(pair[x], pd.unique(pair[x].quantile([i / parts for i in range(parts + 1)])), include_lowest=True).map(lambda i: i.mid)
    grouped = pair[y].groupby(levels.astype(float)).agg(["mean", "size"])
    grouped = grouped[grouped["size"] >= 5]   # an average of a few rows would jump around
    label = f"average {y}"
    figure = _figure()
    figure.add_scatter(x=grouped.index, y=grouped["mean"], mode="lines+markers", line=dict(color=BLUE, width=2),
                       marker=dict(size=9, line=dict(color=SURFACE, width=2)), customdata=grouped["size"],
                       hovertemplate=f"{x}: %{{x:,.4~g}}<br>{label}: %{{y:,.2f}}<br>%{{customdata}} rows<extra></extra>")
    figure.update_xaxes(title=x)
    figure.update_yaxes(rangemode="tozero", title=label)
    table = grouped.rename(columns={"mean": label, "size": "rows"})
    return Chart(f"Average {y} by {x}", figure, _table(table, x), finding)


FIFTHS = ["Lowest fifth", "2nd", "Middle", "4th", "Highest fifth"]


def _relationship_within(pair: pd.DataFrame, size: str, other: str, group: str, finding) -> Chart:
    """When amounts differ a lot between groups (a printer order is 5 units, a paper order 80), compare each row with
    its own group: split every group into fifths by size, then average the other number in each fifth."""
    # The same fifths and averaging as the finding's text (eda.ends): each group counts the same, so the
    # bars and the sentence show the same numbers.
    rank = pair.groupby(group)[size].rank(pct=True)
    fifth = np.clip(np.ceil(rank * 5) - 1, 0, 4).astype(int)
    fifth[rank >= 0.8] = 4
    means = pair[other].groupby([pair[group], fifth]).mean().groupby(level=1).mean()
    grouped = pd.DataFrame({"mean": means, "size": fifth.value_counts()}).reindex(range(5)).dropna()
    labels = [FIFTHS[int(i)] for i in grouped.index]
    figure = _figure()
    figure.add_bar(x=labels, y=grouped["mean"], marker_color=BLUE, width=0.55, text=[_short(v) for v in grouped["mean"]],
                   textposition="outside", cliponaxis=False, customdata=grouped["size"],
                   hovertemplate=f"%{{x}}<br>average {other}: %{{y:,.2f}}<br>%{{customdata}} rows<extra></extra>")
    figure.update_xaxes(type="category", title=f"{size}, compared with other rows of the same {group}")
    figure.update_yaxes(rangemode="tozero", title=f"average {other}")
    table = grouped.rename(columns={"mean": f"average {other}", "size": "rows"})
    table.index = labels
    return Chart(f"Average {other} by {size}, compared within each {group}", figure, _table(table, f"{size} (fifth)"), finding)


def _distribution(values: pd.Series, name: str, unit: str) -> Chart:
    limit = values.quantile(0.99)
    shown = values[values <= limit]
    counts = pd.cut(shown, min(30, max(5, shown.nunique()))).value_counts(sort=False)
    figure = _figure()
    figure.add_bar(x=[i.mid for i in counts.index], y=counts.values, width=[i.length * 0.94 for i in counts.index],
                   marker_color=BLUE, customdata=[f"{_short(max(i.left, shown.min()))} to {_short(i.right)}" for i in counts.index],
                   hovertemplate="%{customdata}<br>%{y:,} rows<extra></extra>")
    figure.update_xaxes(tickformat="~s" if limit >= 10_000 else ",")
    figure.update_layout(barcornerradius=2)
    table = pd.DataFrame({"rows": counts.values}, index=[f"{_short(max(i.left, shown.min()))} to {_short(i.right)}" for i in counts.index])
    hidden = len(values) - len(shown)
    title = f"How {name}{unit} is spread across rows" + (f" (largest {hidden} not shown)" if hidden else "")
    return Chart(title, figure, _table(table, name))


# --- Report-style sheets ----------------------------------------------------------

def _statement_charts(s: Statement, analysis: Analysis) -> list[Chart]:
    mixes = {f.facts["total"]: f for f in analysis.findings if f.kind == "mix"}
    charts = []
    parts = {r for rows in s.total_of.values() for r in rows}
    key = s.lines[[not p and (r in s.total_of or (bool(KEY_LINES.search(i)) and r not in parts))
                   for r, i, p in zip(s.lines.index, s.lines["item"], s.lines["percent"])]]
    key = key.dropna(subset=s.periods).drop_duplicates("item").head(6)
    if len(key):
        charts.append(_small_multiples(key, s.periods))
    seen = set()
    for row, rows in s.total_of.items():
        name = s.lines.at[row, "item"]
        values = s.lines.loc[rows].set_index("item")[s.periods].astype(float)
        if name in seen or (values < 0).any(axis=None) or values.index.duplicated().any():
            continue
        seen.add(name)
        charts.append(_mix(name, values, s.lines.loc[row, s.periods].astype(float)))
        charts[-1].finding = mixes.get(name)
    if not charts:
        charts = _plain_lines(s)
    return charts


def _small_multiples(key: pd.DataFrame, periods: list[str]) -> Chart:
    """One small chart per line. Each has its own scale, because costs would vanish next to revenue."""
    columns = min(3, len(key))
    rows = -(-len(key) // columns)
    figure = make_subplots(rows, columns, subplot_titles=[_wrap(i) for i in key["item"]],
                           horizontal_spacing=0.08, vertical_spacing=0.26 if rows > 1 else 0)
    for n, (_, line) in enumerate(key.iterrows()):
        values = line[periods].astype(float)
        figure.add_bar(x=[_wrap(p, 14) for p in periods], y=values.values, marker_color=BLUE, width=0.35,
                       constraintext="none", textfont=dict(size=12),
                       text=[_short(v) for v in values], textposition="outside", cliponaxis=False,
                       hovertemplate="%{x}<br>%{y:,.0f}<extra></extra>", row=n // columns + 1, col=n % columns + 1)
        top, bottom = max(values.max(), 0), min(values.min(), 0)
        space = (top - bottom or 1) * 0.18    # room for the labels
        figure.update_yaxes(range=[bottom - (space if bottom < 0 else 0), top + space], row=n // columns + 1, col=n % columns + 1)
    _style(figure, 60 + 250 * rows)
    figure.update_yaxes(showticklabels=False, showgrid=False)
    figure.update_annotations(font=dict(size=13, color=INK))
    figure.update_layout(margin_t=48)
    return Chart("Main lines (each has its own scale)", figure, _table(key.set_index("item")[periods], "item"))


def _mix(name: str, values: pd.DataFrame, total: pd.Series) -> Chart:
    usable = [p for p in values.columns if total[p] > 0]
    share = values[usable].div(total[usable]).mul(100)
    order = share[usable[-1]].sort_values(ascending=False).index if usable else share.index
    share = share.loc[order]
    if len(share) > len(SERIES):
        rest = share.iloc[len(SERIES) - 1:].sum()
        share = pd.concat([share.iloc[:len(SERIES) - 1], rest.to_frame(f"Other ({len(order) - len(SERIES) + 1})").T])
    figure = _figure(340 + 12 * len(share))
    for colour, (item, row) in zip(SERIES, share.iterrows()):
        figure.add_bar(name=_wrap(item, 60), y=[_wrap(p, 14) for p in usable], x=row.values, orientation="h", width=0.35,
                       marker=dict(color=colour, line=dict(color=SURFACE, width=2)),
                       text=[f"{v:.0f}%" if v >= 8 else "" for v in row], textposition="inside", insidetextanchor="middle",
                       textangle=0, textfont=dict(color=ON_YELLOW if colour == "#f2a600" else ON_FILL),
                       hovertemplate="%{y}<br>" + item.replace("%", "%%") + ": %{x:.1f}%<extra></extra>")
    figure.update_layout(barmode="stack", barcornerradius=0, showlegend=True, legend_traceorder="normal")
    figure.update_xaxes(ticksuffix="%", range=[0, 100])
    figure.update_yaxes(autorange="reversed", showgrid=False)
    return Chart(f"What {name} is made of", figure, _table(values.loc[order], "item"))


def _plain_lines(s: Statement) -> list[Chart]:
    """No totals to lean on: compare the lines themselves, if there are few enough to tell apart."""
    lines = s.lines[~s.lines["percent"]].dropna(subset=s.periods).drop_duplicates("item").set_index("item")[s.periods]
    if not 1 <= len(lines) <= len(SERIES):
        return []
    figure = _figure()
    for colour, (item, row) in zip(SERIES, lines.iterrows()):
        figure.add_scatter(name=item, x=s.periods, y=row.astype(float), mode="lines+markers", line=dict(color=colour, width=2),
                           marker=dict(size=9, line=dict(color=SURFACE, width=2)),
                           hovertemplate="%{y:,.0f}")
    figure.update_layout(showlegend=len(lines) > 1, hovermode="x unified")
    figure.update_yaxes(rangemode="tozero", tickformat="~s")
    return [Chart("Each line over time", figure, _table(lines, "item"))]


def _wrap(text: str, width: int = 34) -> str:
    text = str(text)
    if len(text) <= width:
        return text
    cut = text.rfind(" ", 0, width)
    return text[:cut] + "<br>" + text[cut + 1:] if cut > 0 else text


def _table(data: pd.Series | pd.DataFrame, index_name: str) -> pd.DataFrame:
    table = data.to_frame() if isinstance(data, pd.Series) else data.copy()
    table.index = table.index.map(str)
    table.index.name = index_name
    return table.reset_index()
