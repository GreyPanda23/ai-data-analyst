"""Write a management report as a Word document.

Run:  .venv/bin/python -m analyst.report samples/sales_orders.csv [--sheet NAME] [--no-ai]
      --no-ai uses the computed wording only, so nothing leaves this computer.
"""

import argparse
import io
import re
import sys
from datetime import date
from pathlib import Path

import pandas as pd
from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

import config
from analyst import llm
from analyst.ask import allowed_to_send, choose_model
from analyst.charts import Chart, build_charts
from analyst.clean import Cleaned
from analyst.eda import KEY_LINES, Analysis, _short, analyse_report
from analyst.insights import (Narrative, capital, column_label, describe, humanise, readable, row_noun, split_key,
                              with_ai, without_ai)
from analyst.loader import LoadError, Table, load_table
from analyst.quality import Report, check_quality
from analyst.static_charts import to_png

INK, GREY = RGBColor(0x19, 0x19, 0x19), RGBColor(0x66, 0x66, 0x66)


def context(table: Table, report: Report, analysis: Analysis) -> str:
    """One line about the data, for the AI and for the top of the report."""
    if report.statement:
        periods = report.statement.periods
        return f"{len(report.statement.lines)} line items, {periods[0]} to {periods[-1]}"
    text = f"{len_rows(report, analysis):,} {row_noun(report)}"
    if analysis.monthly is not None:
        text += f", {analysis.monthly.index[0].strftime('%B %Y')} to {analysis.monthly.index[-1].strftime('%B %Y')}"
    return text + (f", amounts in {analysis.unit}" if analysis.unit else "")


def len_rows(report: Report, analysis: Analysis) -> int:
    removed = sum(i.count for i in report.issues if i.check == "duplicate_rows" and i.severity == "high")
    return report.rows - removed


def write_report(table: Table, report: Report, analysis: Analysis, cleaned: Cleaned | None, charts: list[Chart],
                 story: Narrative, path: Path | None = None) -> Path:
    if path is None:
        name = Path(table.source).stem + (f" - {table.sheet}" if table.sheet else "")
        path = config.REPORTS_DIR / (re.sub(r"[^\w\- ]+", "_", name) + ".docx")
    path.parent.mkdir(parents=True, exist_ok=True)
    names, noun = {c.name: column_label(c.name) for c in report.columns}, row_noun(report)
    doc = _new_document()

    title = Path(table.source).stem.replace("_", " ")
    doc.add_heading(capital(title) + ": management report", 0)
    _small(doc, f"{table.source}{f', sheet {table.sheet}' if table.sheet else ''} · {context(table, report, analysis)} · "
                f"{date.today().strftime('%d %B %Y').lstrip('0')}")

    doc.add_heading("Summary", 1)
    for sentence in story.summary:
        doc.add_paragraph(sentence, style="List Bullet")
    if not story.summary:
        doc.add_paragraph("No pattern in this data was strong enough to report.")
    _key_figures(doc, report, analysis, noun)

    if story.insights:
        doc.add_heading("Key findings", 1)
    overview = next((c for c in charts if report.statement and c.finding is None), None)
    if overview:
        _chart(doc, overview, names, noun)
    originals = {id(new): old for new, old in zip(story.all_findings, analysis.findings)}
    for insight in story.insights:
        doc.add_heading(insight.heading, 2)
        if insight.text:
            doc.add_paragraph(insight.text)
            _small(doc, f"Computed: {insight.finding.title}. {insight.finding.detail}")
        else:
            doc.add_paragraph(insight.finding.detail)
        original = originals.get(id(insight.finding))
        chart = next((c for c in charts if original is not None and c.finding is original), None)
        if chart:
            _chart(doc, chart, names, noun)

    if story.suggestions:
        doc.add_heading("Suggestions to discuss", 1)
        _small(doc, "Written by AI from the findings above. It doesn't know your business, budget or plans, "
                    "so treat these as ideas, not advice.")
        for s in story.suggestions:
            paragraph = doc.add_paragraph(style="List Number")
            paragraph.add_run(f"{s.action}. ").bold = True
            paragraph.add_run(s.reason)

    if story.others:
        doc.add_heading("Also found", 1)
        for f in story.others:
            doc.add_paragraph(f"{f.title}.", style="List Bullet")

    _data_quality(doc, report, cleaned, names, noun)
    doc.add_heading("How this report was made", 1)
    doc.add_paragraph("All numbers were computed from the file by fixed rules, not by AI. Patterns are reported only if they "
                      "are large and unlikely to be chance, but a pattern never proves its cause.")
    doc.add_paragraph(f"The AI model {story.model} wrote the summary, the explanations and the suggestions. Text with numbers "
                      "that don't appear in the findings was removed automatically. That check can't catch every mistake, so "
                      "compare the text with the line marked “Computed” below it before you rely on it." if story.model else
                      "No AI was used for the text.")
    doc.save(str(path))
    return path


# --- Parts ----------------------------------------------------------------------

def _key_figures(doc, report: Report, a: Analysis, noun: str) -> None:
    if report.statement:
        s = report.statement
        key = s.lines[[r in s.total_of or bool(KEY_LINES.search(i)) for r, i in zip(s.lines.index, s.lines["item"])]]
        key = (key if len(key) else s.lines).drop_duplicates("item").head(8)
        rows = [[line["item"], *("" if pd.isna(line[p]) else f"{line[p]:.1%}" if line["percent"] and abs(line[p]) < 20
                                 else f"{line[p]:,.0f}" for p in s.periods)] for _, line in key.iterrows()]
        _table(doc, ["", *s.periods], rows, numbers_from=1)
        return
    if not a.measure:
        return
    unit = f"{a.unit} " if a.unit else ""
    total, count = a.summary.at[a.measure, "total"], a.summary.at[a.measure, "count"]
    rows = [[f"Total {column_label(a.measure)}", f"{unit}{total:,.0f}"], [capital(noun), f"{len_rows(report, a):,}"],
            [f"Average per {noun.removesuffix('s')}", f"{unit}{total / count:,.0f}"]]
    if growth := next((f for f in a.findings if f.kind == "growth"), None):
        g = growth.facts
        rows += [[f"{capital(column_label(a.measure))}, {g[p]}", f"{unit}{g[f'total_{p}']:,.0f}"] for p in ("before", "now")]
        rows.append(["Change", f"{g['change_pct']:+.1f}%"])
    _table(doc, ["Key figure", "Value"], rows, numbers_from=1)


def _data_quality(doc, report: Report, cleaned: Cleaned | None, names: dict, noun: str) -> None:
    doc.add_heading("How good is the data?", 1)
    problems = [i for i in report.issues if i.severity != "info"]
    if not problems:
        doc.add_paragraph("No problems were found in the data.")
        for note in report.notes[1:]:
            doc.add_paragraph(note, style="List Bullet")
        return
    if cleaned is None:
        doc.add_paragraph(f"{len(problems)} point(s) to check:")
        for i in problems:
            doc.add_paragraph(f"{i.column + ': ' if i.column else ''}{i.message} {i.suggestion}", style="List Bullet")
        return
    doc.add_paragraph(f"{report.score:.0f}% of the rows had no problem. The analysis used a corrected copy; "
                      "the original file is unchanged.")
    decide = [c for c in cleaned.changes if c.action == "kept"]
    if decide:
        doc.add_paragraph("Please check these. They are still included in the numbers above:")
        for c in decide:
            rows = ", ".join(map(str, c.rows[:8])) + (", …" if len(c.rows) > 8 else "")
            doc.add_paragraph(f"{capital(humanise(c.column, names)) if c.column else 'Whole rows'}: "
                              f"{humanise(c.what, names)} (file rows {rows})", style="List Bullet")
    done = [[capital(humanise(c.column, names)) if c.column else "Whole rows", str(len(c.rows)), c.what,
             {"fixed": "Corrected", "left out": "Left out"}[c.action]] for c in cleaned.changes if c.action != "kept"]
    done += [[capital(column_label(i.column)), str(i.count), "Empty cells", "Left out of averages"]
             for i in problems if i.check == "missing"]
    if done:
        doc.add_paragraph("Handled automatically:")
        _table(doc, ["Column", "Cells", "Problem", "Action"], done)


def _chart(doc, chart: Chart, names: dict, noun: str) -> None:
    title = capital(humanise(chart.title, names, noun))
    caption = doc.add_paragraph()
    caption.paragraph_format.keep_with_next = True
    caption.paragraph_format.space_after = Pt(2)
    run = caption.add_run(title)
    run.bold, run.font.size = True, Pt(9.5)
    if x_title := chart.figure.layout.xaxis.title.text:
        chart.figure.layout.xaxis.title.text = capital(humanise(x_title, names))
    picture = doc.add_picture(io.BytesIO(to_png(chart.figure)), width=Inches(6.5))
    picture._inline.docPr.set("descr", f"Chart: {title}")   # read aloud by screen readers


# --- Word formatting --------------------------------------------------------------

def _new_document():
    doc = Document()
    for section in doc.sections:
        section.left_margin = section.right_margin = Inches(1)
        section.top_margin = section.bottom_margin = Inches(0.9)
    style = doc.styles["Normal"]
    style.font.name, style.font.size = "Calibri", Pt(11)
    style.paragraph_format.space_after = Pt(6)
    for name, size in (("Title", 22), ("Heading 1", 15), ("Heading 2", 12)):
        heading = doc.styles[name]
        heading.font.name, heading.font.size, heading.font.color.rgb, heading.font.bold = "Calibri", Pt(size), INK, True
        fonts = heading.element.get_or_add_rPr().get_or_add_rFonts()
        for kind in ("asciiTheme", "hAnsiTheme"):     # otherwise the template's own font wins
            fonts.attrib.pop(qn(f"w:{kind}"), None)
    if (border := doc.styles["Title"].element.pPr.find(qn("w:pBdr"))) is not None:
        border.getparent().remove(border)
    return doc


def _small(doc, text: str) -> None:
    run = doc.add_paragraph().add_run(text)
    run.font.size, run.font.color.rgb = Pt(9), GREY


def _table(doc, header: list[str], rows: list[list[str]], numbers_from: int | None = None) -> None:
    table = doc.add_table(rows=1, cols=len(header), style="Light List")
    table.alignment = WD_TABLE_ALIGNMENT.LEFT
    for r, values in enumerate([header, *rows]):
        row = table.rows[0] if r == 0 else table.add_row()
        split = OxmlElement("w:cantSplit")      # keep a row on one page
        row._tr.get_or_add_trPr().append(split)
        for c, value in enumerate(values):
            paragraph = row.cells[c].paragraphs[0]
            paragraph.paragraph_format.space_after = Pt(1)
            run = paragraph.add_run(str(value))
            run.font.size = Pt(9.5)
            if numbers_from is not None and c >= numbers_from:
                paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    repeat = OxmlElement("w:tblHeader")         # repeat the header if the table continues on the next page
    table.rows[0]._tr.get_or_add_trPr().append(repeat)
    doc.add_paragraph().paragraph_format.space_after = Pt(2)


def main() -> None:
    parser = argparse.ArgumentParser(description="Write a management report (Word) about a CSV or Excel file")
    parser.add_argument("path")
    parser.add_argument("--sheet", help="Excel sheet name (default: the first)")
    parser.add_argument("--measure", help="the main number to analyse (default: chosen from the column names)")
    parser.add_argument("--no-ai", action="store_true", help="use the computed wording only; nothing leaves this computer")
    parser.add_argument("--model", help="part of a model's name, e.g. nemotron or llama")
    parser.add_argument("--yes", action="store_true", help="don't ask before sending the findings to a cloud model")
    args = parser.parse_args()
    try:
        if args.model:
            choose_model(args.model)
        table = load_table(args.path, args.sheet)
        report = check_quality(table)
        analysis, cleaned = analyse_report(report, args.measure)
        if analysis is None:
            sys.exit(report.notes[0])
        findings, about = readable(analysis, report), context(table, report, analysis)
        use_ai = not args.no_ai
        if use_ai and not allowed_to_send(Path(args.path), f"{about}\n{describe(findings, split_key(findings)[0])}", args.yes):
            print("\nNothing was sent. Writing the report without AI.")
            use_ai = False
        if use_ai:
            llm.check_ready()
        story = with_ai(findings, about) if use_ai else without_ai(findings)
        path = write_report(table, report, analysis, cleaned, build_charts(report, analysis, cleaned), story)
    except (LoadError, ValueError, llm.LLMUnavailable) as e:
        sys.exit(f"Error: {e}")
    for text in story.dropped:
        print(f"left out: {text}")
    print(f"Report: {path}")


if __name__ == "__main__":
    main()
