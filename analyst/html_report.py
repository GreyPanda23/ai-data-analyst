"""Write the analysis as one HTML file that opens in any browser, also offline."""

import re
from html import escape
from pathlib import Path

import pandas as pd

import config
from analyst.charts import Chart
from analyst.clean import Cleaned
from analyst.eda import Analysis
from analyst.loader import Table
from analyst.quality import Report

CSS = """
:root { color-scheme: light }
body { font: 15px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; color: #191919; background: #f9f9f9; margin: 0 }
main { max-width: 960px; margin: 0 auto; padding: 32px 16px }
h1 { font-size: 26px; margin: 0 } h2 { font-size: 19px; margin: 40px 0 12px } h3 { font-size: 15px; margin: 0 0 8px }
p, li { max-width: 75ch } .muted { color: #666 } ul { padding-left: 20px } li { margin: 8px 0 }
section.card { background: #fff; border: 1px solid #e7e7e7; border-radius: 8px; padding: 16px; margin: 16px 0 }
.scroll { overflow-x: auto } table { border-collapse: collapse; font-size: 13px; font-variant-numeric: tabular-nums }
th, td { padding: 5px 12px 5px 0; border-bottom: 1px solid #e7e7e7; text-align: left; vertical-align: top }
td.n, th.n { text-align: right } summary { cursor: pointer; color: #666; font-size: 13px }
"""


def write_html(table: Table, report: Report, analysis: Analysis, cleaned: Cleaned | None, charts: list[Chart],
               path: Path | None = None) -> Path:
    if path is None:
        name = Path(table.source).stem + (f" - {table.sheet}" if table.sheet else "")
        path = config.REPORTS_DIR / (re.sub(r"[^\w\- ]+", "_", name) + ".html")
    path.parent.mkdir(parents=True, exist_ok=True)
    title = escape(table.source + (f" · {table.sheet}" if table.sheet else ""))
    body = [f"<h1>{title}</h1><p class=muted>{report.rows:,} rows · {report.score}% without a data problem</p>"]
    if notes := table.notes + report.notes:
        body.append("<ul class=muted>" + "".join(f"<li>{escape(n)}</li>" for n in notes) + "</ul>")

    body.append("<h2>Findings</h2>")
    body.append("<ul>" + "".join(f"<li><b>{escape(f.title)}</b><br><span class=muted>{escape(f.detail)}</span></li>"
                                 for f in analysis.findings) + "</ul>" if analysis.findings else
                "<p>No pattern was strong enough to report.</p>")
    body.append("<h2>Charts</h2>" if charts else "")
    for i, chart in enumerate(charts):
        # plotly's code goes in once, inside the file, so the report works without internet
        html = chart.figure.to_html(full_html=False, include_plotlyjs=i == 0, config={"displayModeBar": False, "responsive": True})
        body.append(f"<section class=card><h3>{escape(chart.title)}</h3>{html}"
                    f"<details><summary>Show the numbers</summary>{_table(chart.table)}</details></section>")

    problems = [i for i in report.issues if i.severity != "info"]
    body.append("<h2>Data problems</h2>")
    body.append(_table(pd.DataFrame([{"severity": i.severity, "column": i.column or "whole rows", "rows": i.count,
                                      "problem": i.message, "suggestion": i.suggestion} for i in problems]))
                if problems else "<p>None found.</p>")
    if cleaned and cleaned.changes:
        body.append("<h2>What was done about them</h2><p class=muted>On a copy. The original file is unchanged.</p>")
        body.append(_table(pd.DataFrame([{"action": c.action, "column": c.column or "whole rows", "rows": len(c.rows),
                                          "what": c.what} for c in cleaned.changes])))
    path.write_text(f"<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width'>"
                    f"<title>{title}</title><style>{CSS}</style><main>{''.join(body)}</main></html>", encoding="utf-8")
    return path


def _table(df: pd.DataFrame) -> str:
    numeric = [pd.api.types.is_numeric_dtype(df[c]) for c in df.columns]
    head = "".join(f"<th{' class=n' if n else ''}>{escape(str(c))}</th>" for c, n in zip(df.columns, numeric))
    rows = "".join("<tr>" + "".join(f"<td{' class=n' if n else ''}>{_cell(v)}</td>" for v, n in zip(row, numeric)) + "</tr>"
                   for row in df.itertuples(index=False))
    return f"<div class=scroll><table><tr>{head}</tr>{rows}</table></div>"


def _cell(value) -> str:
    if not isinstance(value, str) and pd.isna(value):
        return ""
    if isinstance(value, float):
        return f"{value:,.2f}".removesuffix(".00")
    return f"{value:,}" if isinstance(value, int) else escape(str(value))
