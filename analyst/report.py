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
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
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
    """Page 1 answers "what do I need to know?": key numbers, summary, what needs attention. Then each finding with its
    chart, other observations, how good the data is, and an appendix with the method and the evidence for the AI text."""
    if path is None:
        name = Path(table.source).stem + (f" - {table.sheet}" if table.sheet else "")
        path = config.REPORTS_DIR / (re.sub(r"[^\w\- ]+", "_", name) + ".docx")
    path.parent.mkdir(parents=True, exist_ok=True)
    names, noun = {c.name: column_label(c.name) for c in report.columns}, row_noun(report)
    title = capital(Path(table.source).stem.replace("_", " ")) + ": management report"
    doc = _new_document(title)

    # --- Page 1 ---
    doc.add_heading(title, 0)
    _small(doc, f"{table.source}{f', sheet {table.sheet}' if table.sheet else ''} · {context(table, report, analysis)} · "
                f"{date.today().strftime('%d %B %Y').lstrip('0')}")
    _key_figures(doc, report, analysis, noun)
    doc.add_heading("Summary", 1)
    for sentence in story.summary:
        doc.add_paragraph(sentence, style="List Bullet")
    if not story.summary:
        doc.add_paragraph("No pattern in this data was strong enough to report.")
    if cleaned is not None and (line := _quality_line(report, cleaned, noun)):
        doc.add_paragraph(line, style="List Bullet")
    attention = _attention(story, cleaned, noun)
    if attention:
        doc.add_heading("Needs attention", 1)
        for item in attention:
            doc.add_paragraph(item, style="List Bullet")
    if story.suggestions:
        doc.add_heading("Suggestions to discuss", 1)
        _small(doc, "Written by AI from the findings in this report. It doesn't know your business, budget or plans, "
                    "so treat these as ideas, not advice.")
        for s in story.suggestions:
            paragraph = doc.add_paragraph(style="List Number")
            paragraph.add_run(f"{s.action}. ").bold = True
            paragraph.add_run(s.reason)
    parts = ["Key findings"] * bool(story.insights) + ["Other observations"] * bool(story.others) + \
        ["How good is the data?", "Appendix: how this report was made"]
    _small(doc, "In this report: " + " · ".join(parts))

    # --- Findings ---
    figure = 0
    overview = next((c for c in charts if report.statement and c.finding is None), None)
    originals = {id(new): old for new, old in zip(story.all_findings, analysis.findings)}
    if story.insights or overview:
        _page_break(doc)
        doc.add_heading("Key findings", 1)
    if overview:
        figure += 1
        _chart(doc, overview, names, noun, figure)
    for insight in story.insights:
        doc.add_heading(insight.heading, 2)
        _keep(doc.add_paragraph(insight.text or insight.finding.detail))
        original = originals.get(id(insight.finding))
        chart = next((c for c in charts if original is not None and c.finding is original), None)
        if chart:
            figure += 1
            _chart(doc, chart, names, noun, figure)

    if story.others:
        doc.add_heading("Other observations", 1)
        _table(doc, ["Observation", "Detail"], [[f.title, f.detail] for f in story.others], widths=[2.6, 3.9])

    _data_quality(doc, report, cleaned, names, noun)
    _appendix(doc, story)
    doc.save(str(path))
    return path


# --- Parts ----------------------------------------------------------------------

def _key_figures(doc, report: Report, a: Analysis, noun: str) -> None:
    """The handful of numbers a manager looks for first, as big figures in a row."""
    if report.statement:
        s = report.statement
        key = s.lines[[r in s.total_of or bool(KEY_LINES.search(i)) for r, i in zip(s.lines.index, s.lines["item"])]]
        key = (key if len(key) else s.lines).drop_duplicates("item").head(8)
        rows = [[line["item"], *("" if pd.isna(line[p]) else f"{line[p]:.1%}" if line["percent"] and abs(line[p]) < 20
                                 else f"{line[p]:,.0f}" for p in s.periods)] for _, line in key.iterrows()]
        doc.add_heading("Key figures", 1)
        first = min(2.6, 6.5 - 0.9 * len(s.periods))
        _table(doc, ["", *s.periods], rows, numbers_from=1, widths=[first] + [(6.5 - first) / len(s.periods)] * len(s.periods))
        return
    unit = f"{a.unit} " if a.unit else ""
    tiles = [(f"{len_rows(report, a):,}", capital(noun))]
    if a.measure:
        total, count = a.summary.at[a.measure, "total"], a.summary.at[a.measure, "count"]
        tiles.insert(0, (f"{unit}{_short(total)}", f"Total {column_label(a.measure)}"))
        tiles.append((f"{unit}{_short(total / count)}", f"Average per {noun.removesuffix('s')}"))
    if growth := next((f for f in a.findings if f.kind == "growth"), None):
        g = growth.facts
        tiles.append((f"{g['change_pct']:+.0f}%", f"{capital(column_label(a.measure or 'rows'))}, {g['now']} vs {g['before']}"))
    elif a.monthly is not None:
        tiles.append((f"{len(a.monthly)}", "Months of data"))
    _tiles(doc, tiles)


def _quality_line(report: Report, cleaned: Cleaned, noun: str) -> str:
    check = sum(1 for c in cleaned.changes if c.action == "kept")
    return (f"Data quality: {report.score:.0f}% of the {noun} had no problem. Obvious errors were corrected or left out"
            + (f", and {check} point{'s' if check != 1 else ''} need{'s' if check == 1 else ''} checking." if check else "."))


def _attention(story: Narrative, cleaned: Cleaned | None, noun: str) -> list[str]:
    """What a manager should look at, chosen by rules from the findings: falls, drops and doubtful data. Not advice."""
    items = []
    for f in story.all_findings:
        falling = (f.kind == "growth" and f.facts.get("change_pct", 0) < 0) or \
                  (f.kind == "shift" and f.facts["share_after_pct"] < f.facts["share_before_pct"]) or \
                  (f.kind == "turning" and "negative" in f.title)
        if falling:
            items.append(f"{f.title}. Worth finding out why.")
    if outlier := next((f for f in story.all_findings if f.kind == "outlier"), None):
        items.append(f"{outlier.title} (see How good is the data?).")
    if cleaned is not None and (check := [c for c in cleaned.changes if c.action == "kept"]):
        items.append(f"{len(check)} doubtful point{'s' if len(check) != 1 else ''} in the data, still included in the "
                     "numbers (see How good is the data?).")
    return items


def _data_quality(doc, report: Report, cleaned: Cleaned | None, names: dict, noun: str) -> None:
    doc.add_heading("How good is the data?", 1)
    problems = [i for i in report.issues if i.severity != "info"]
    if not problems:
        doc.add_paragraph("No problems were found in the data.")
        for note in report.notes[1:]:
            doc.add_paragraph(note, style="List Bullet")
        return
    if cleaned is None:
        doc.add_paragraph(f"{len(problems)} point{'s' if len(problems) != 1 else ''} to check:")
        _table(doc, ["Where", "Problem", "Suggestion"],
               [[i.column or "Whole rows", i.message, i.suggestion] for i in problems], widths=[1.4, 2.8, 2.3])
        return
    column = lambda c: capital(humanise(c.column, names)) if c.column else "Whole rows"
    cells = lambda action: sum(len(c.rows) for c in cleaned.changes if c.action == action and c.column)
    check = [c for c in cleaned.changes if c.action == "kept"]
    _tiles(doc, [(f"{report.score:.0f}%", f"{capital(noun)} with no problem"), (f"{cells('fixed'):,}", "Cells corrected"),
                 (f"{cells('left out'):,}", "Cells left out (wrong)"), (f"{len(check)}", "Points to check")])
    doc.add_paragraph("The analysis used a corrected copy. Your original file is unchanged.")
    if check:
        doc.add_heading("Please check these", 2)
        _keep(doc.add_paragraph("They might be mistakes or might be real, so they're still included in the numbers."))
        _table(doc, ["Column", "What we noticed", "File rows"],
               [[column(c), capital(humanise(c.what, names)), _rows(c.rows)] for c in check], widths=[1.3, 3.6, 1.6])
    merged: dict[tuple, set] = {}
    for c in cleaned.changes:
        if c.action != "kept":
            merged.setdefault((column(c), c.what, c.action), set()).update(c.rows)
    done = [[col, f"{len(rows):,}", what, {"fixed": "Corrected", "left out": "Left out"}[action]]
            for (col, what, action), rows in merged.items()]
    done += [[capital(column_label(i.column)), f"{i.count:,}", "Empty cells", "Left out of averages"]
             for i in problems if i.check == "missing"]
    if done:
        doc.add_heading("Handled automatically", 2)
        _table(doc, ["Column", "Cells", "Problem", "Action"], done, widths=[1.5, 0.7, 2.9, 1.4])


def _appendix(doc, story: Narrative) -> None:
    doc.add_heading("Appendix: how this report was made", 1)
    doc.add_paragraph("All numbers were computed from the file by fixed rules, not by AI. Patterns are reported only if they "
                      "are large and unlikely to be chance, but a pattern never proves its cause.")
    if not story.model:
        doc.add_paragraph("No AI was used for the text.")
        return
    doc.add_paragraph(f"The AI model {story.model} wrote the summary, the explanations of the key findings and the "
                      "suggestions. Text with numbers that don't appear in the findings was removed automatically. That "
                      "check can't catch every mistake, so compare each explanation with the computed evidence below "
                      "before you rely on it.")
    rows = [[i.heading, f"{i.finding.title}. {i.finding.detail}"] for i in story.insights if i.text]
    if rows:
        doc.add_heading("The evidence behind each explanation", 2)
        _table(doc, ["Finding", "Computed evidence"], rows, widths=[2.2, 4.3])


def _chart(doc, chart: Chart, names: dict, noun: str, number: int) -> None:
    title = capital(humanise(chart.title, names, noun))
    caption = _keep(doc.add_paragraph())
    caption.paragraph_format.space_after = Pt(2)
    run = caption.add_run(f"Figure {number}. ")
    run.bold, run.font.size, run.font.color.rgb = True, Pt(9.5), ACCENT
    run = caption.add_run(title)
    run.bold, run.font.size = True, Pt(9.5)
    for axis in (chart.figure.layout.xaxis, chart.figure.layout.yaxis):
        if axis.title.text:
            axis.title.text = capital(humanise(axis.title.text, names, noun))
    picture = doc.add_picture(io.BytesIO(to_png(chart.figure)), width=Inches(6.3))
    picture._inline.docPr.set("descr", f"Chart: {title}")   # read aloud by screen readers
    doc.paragraphs[-1].paragraph_format.space_after = Pt(14)


def _rows(rows: list[int]) -> str:
    return ", ".join(map(str, rows[:8])) + (f" and {len(rows) - 8} more" if len(rows) > 8 else "")


# --- Word formatting --------------------------------------------------------------

ACCENT, TILE, RULE, HEADER = RGBColor(0x1F, 0x5F, 0xAD), "EEF3FA", "BFBFBF", "F2F2F2"


def _new_document(title: str):
    doc = Document()
    for section in doc.sections:
        section.left_margin = section.right_margin = Inches(1)
        section.top_margin = section.bottom_margin = Inches(0.9)
        _footer(section, title)
    style = doc.styles["Normal"]
    style.font.name, style.font.size = "Calibri", Pt(11)
    style.paragraph_format.space_after = Pt(6)
    for name, size, colour, before in (("Title", 24, INK, 0), ("Heading 1", 16, ACCENT, 18), ("Heading 2", 12.5, INK, 12)):
        heading = doc.styles[name]
        heading.font.name, heading.font.size, heading.font.color.rgb, heading.font.bold = "Calibri", Pt(size), colour, True
        heading.paragraph_format.space_before, heading.paragraph_format.space_after = Pt(before), Pt(4)
        heading.paragraph_format.keep_with_next = True
        fonts = heading.element.get_or_add_rPr().get_or_add_rFonts()
        for kind in ("asciiTheme", "hAnsiTheme"):     # otherwise the template's own font wins
            fonts.attrib.pop(qn(f"w:{kind}"), None)
    if (border := doc.styles["Title"].element.pPr.find(qn("w:pBdr"))) is not None:
        border.getparent().remove(border)
    return doc


def _footer(section, title: str) -> None:
    """The report's name on the left of every page and the page number on the right."""
    paragraph = section.footer.paragraphs[0]
    run = paragraph.add_run(title + "\t\t")     # the Footer style has a centre tab, then a right tab at the margin
    run.font.size, run.font.color.rgb = Pt(8.5), GREY
    for text in ("Page ", None, " of ", "NUMPAGES"):
        run = paragraph.add_run()
        run.font.size, run.font.color.rgb = Pt(8.5), GREY
        if text in ("Page ", " of "):
            run.text = text
        else:
            _field(run, text or "PAGE")


def _field(run, code: str) -> None:
    """A Word field such as the page number, filled in by Word (and Pages) when the document is shown."""
    for kind, value in (("begin", None), ("code", code), ("separate", None), ("text", "1"), ("end", None)):
        if kind == "code":
            element = OxmlElement("w:instrText")
            element.set(qn("xml:space"), "preserve")
            element.text = f" {value} "
        elif kind == "text":
            element = OxmlElement("w:t")
            element.text = value
        else:
            element = OxmlElement("w:fldChar")
            element.set(qn("w:fldCharType"), kind)
        run._r.append(element)


def _small(doc, text: str) -> None:
    run = doc.add_paragraph().add_run(text)
    run.font.size, run.font.color.rgb = Pt(9), GREY


def _keep(paragraph):
    """Keep this paragraph on the same page as the next one (a heading with its text, a caption with its chart)."""
    paragraph.paragraph_format.keep_with_next = True
    return paragraph


def _page_break(doc) -> None:
    doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)


def _tiles(doc, tiles: list[tuple[str, str]]) -> None:
    """Big numbers side by side, each with a small label under it."""
    table = doc.add_table(rows=1, cols=len(tiles))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    _borders(table, outside=False, inside=False)
    _fixed_widths(table, [6.5 / len(tiles)] * len(tiles))
    for cell, (value, label) in zip(table.rows[0].cells, tiles):
        _shade(cell, TILE)
        cell.width = Inches(6.5 / len(tiles))
        top = cell.paragraphs[0]
        top.paragraph_format.space_before, top.paragraph_format.space_after = Pt(6), Pt(0)
        run = top.add_run(value)
        run.bold, run.font.size, run.font.color.rgb = True, Pt(18), ACCENT
        bottom = cell.add_paragraph()
        bottom.paragraph_format.space_after = Pt(6)
        run = bottom.add_run(label)
        run.font.size, run.font.color.rgb = Pt(8.5), GREY
        for p in (top, bottom):
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _spacer(doc)


def _table(doc, header: list[str], rows: list[list[str]], numbers_from: int | None = None,
           widths: list[float] | None = None) -> None:
    """A plain table: a shaded header row, thin lines between rows, no boxes. It looks the same in Word and Pages."""
    table = doc.add_table(rows=1, cols=len(header))
    table.alignment = WD_TABLE_ALIGNMENT.LEFT
    _borders(table, outside=True, inside=False)
    widths = widths or [6.5 / len(header)] * len(header)
    _fixed_widths(table, widths)
    for r, values in enumerate([header, *rows]):
        row = table.rows[0] if r == 0 else table.add_row()
        row._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))      # keep a row on one page
        for c, value in enumerate(values):
            cell = row.cells[c]
            cell.width = Inches(widths[c])
            if r == 0:
                _shade(cell, HEADER)
            paragraph = cell.paragraphs[0]
            paragraph.paragraph_format.space_before = paragraph.paragraph_format.space_after = Pt(2)
            run = paragraph.add_run(str(value))
            run.font.size, run.bold = Pt(9.5), r == 0
            if numbers_from is not None and c >= numbers_from:
                paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    table.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))   # repeat the header on the next page
    _spacer(doc)


def _fixed_widths(table, widths: list[float]) -> None:
    """Column widths that Word and Pages both respect: a fixed layout and a grid that says how wide each column is."""
    table.autofit = False
    layout = OxmlElement("w:tblLayout")
    layout.set(qn("w:type"), "fixed")
    table._tbl.tblPr.append(layout)
    for column, width in zip(table._tbl.tblGrid.findall(qn("w:gridCol")), widths):
        column.set(qn("w:w"), str(int(width * 1440)))     # in twentieths of a point


def _shade(cell, colour: str) -> None:
    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:color"), "auto")
    shading.set(qn("w:fill"), colour)
    cell._tc.get_or_add_tcPr().append(shading)


def _borders(table, outside: bool, inside: bool) -> None:
    """Thin grey lines above and below the table and between rows; no vertical lines."""
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        line = OxmlElement(f"w:{edge}")
        visible = (edge in ("top", "bottom") and outside) or edge == "insideH" and (outside or inside)
        line.set(qn("w:val"), "single" if visible else "nil")
        if visible:
            line.set(qn("w:sz"), "4")
            line.set(qn("w:color"), RULE)
        borders.append(line)
    table._tbl.tblPr.append(borders)


def _spacer(doc) -> None:
    doc.add_paragraph().paragraph_format.space_after = Pt(2)


def main() -> None:
    parser = argparse.ArgumentParser(description="Write a management report (Word) about a CSV, Excel or Python file")
    parser.add_argument("path")
    parser.add_argument("--sheet", help="Excel sheet or Python table name (default: the first)")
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
