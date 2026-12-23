import json
import sys

import pytest
from docx import Document

import config
from analyst import llm, report
from analyst.charts import build_charts
from analyst.eda import Finding, _short, analyse_report
from analyst.insights import column_label, humanise, readable, row_noun, with_ai, without_ai
from analyst.loader import load_table
from analyst.quality import check_quality
from analyst.static_charts import to_png

FINDINGS = [Finding("growth", "Revenue rose 26% in 2025", "AED 3.68M → AED 4.65M.", {"change_pct": 26.2}),
            Finding("shift", "Oman went from 16% to 5% of all orders", "From about July 2025.", {"share_before_pct": 15.9}),
            Finding("outlier", "1 unusual row to check", "row 244", {})]


def load(name):
    table = load_table(config.SAMPLES_DIR / name)
    quality = check_quality(table)
    return table, quality, *analyse_report(quality)


@pytest.fixture
def ai_says(monkeypatch):
    def set_reply(reply):
        monkeypatch.setattr(llm, "chat", lambda system, user: reply if isinstance(reply, str) else json.dumps(reply))
    return set_reply


def words(path):
    doc = Document(str(path))
    return "\n".join([p.text for p in doc.paragraphs] + [c.text for t in doc.tables for r in t.rows for c in r.cells])


# --- AI text ---

def test_good_text_is_used(ai_says):
    ai_says({"summary": [{"text": "Revenue grew 26% to AED 4.65M.", "based_on": ["F1"]}],
             "insights": [{"finding": "F1", "heading": "Strong growth", "text": "Sales reached 4.65M."}],
             "suggestions": [{"action": "Ask the Oman team what changed", "reason": "Its share fell to 5%.", "based_on": ["F2"]}]})
    story = with_ai(FINDINGS, "orders, 2024 to 2025")
    assert story.summary == ["Revenue grew 26% to AED 4.65M."] and story.dropped == []
    assert [i.heading for i in story.insights] == ["Strong growth", "Oman went from 16% to 5% of all orders"]   # F2: computed wording
    assert story.suggestions[0].action == "Ask the Oman team what changed" and story.others == [FINDINGS[2]]


def test_invented_numbers_and_unsupported_claims_are_dropped(ai_says):
    ai_says({"summary": [{"text": "Profit rose 40%.", "based_on": ["F1"]}, {"text": "The market is booming.", "based_on": []}],
             "insights": [{"finding": "F1", "heading": "Up 31%", "text": ""}, {"finding": "F9", "heading": "Ghost", "text": "Boo"}],
             "suggestions": [{"action": "Set a target of AED 6M", "reason": "Growth.", "based_on": ["F1"]}]})
    story = with_ai(FINDINGS, "")
    assert story.summary == without_ai(FINDINGS).summary and story.suggestions == []
    assert story.insights[0].heading == "Revenue rose 26% in 2025"
    assert len(story.dropped) == 5


def test_a_number_from_another_finding_does_not_count(ai_says):
    ai_says({"summary": [{"text": "Revenue rose 16%.", "based_on": ["F1"]}]})   # 16% belongs to F2
    assert "16%" in with_ai(FINDINGS, "").dropped[0]


@pytest.mark.parametrize("reply", ["Sorry, I can't.", "{broken", "[]", {"summary": "text", "insights": [1], "suggestions": None}])
def test_unusable_replies_fall_back_to_computed_wording(ai_says, reply):
    ai_says(reply)
    assert with_ai(FINDINGS, "").summary == without_ai(FINDINGS).summary


def test_no_findings_needs_no_ai(monkeypatch):
    monkeypatch.setattr(llm, "chat", lambda *a: pytest.fail("AI was called"))
    assert with_ai([], "").summary == []


# --- Wording ---

def test_readable_words():
    assert column_label("discount_pct") == "discount %" and column_label("Revenue") == "Revenue"
    assert humanise("8 rows; average per row of unit_price", {"unit_price": "unit price"}, "deliveries") == \
        "8 deliveries; average per delivery of unit price"


def test_rows_are_named_after_the_id():
    _, quality, analysis, _ = load("sales_orders.csv")
    assert row_noun(quality) == "orders"
    text = " ".join(f.title + f.detail for f in readable(analysis, quality) if f.kind != "outlier")
    assert "rows" not in text and "_" not in text


# --- The document ---

@pytest.mark.parametrize("name, pictures", [("sales_orders.csv", 5), ("targets_2025.xlsx", 1)])
def test_report_without_ai(tmp_path, name, pictures):
    table, quality, analysis, cleaned = load(name)
    story = without_ai(readable(analysis, quality))
    path = report.write_report(table, quality, analysis, cleaned, build_charts(quality, analysis, cleaned), story, tmp_path / "r.docx")
    text = words(path)
    assert "No AI was used" in text and "Suggestions" not in text
    assert len(Document(str(path)).inline_shapes) >= pictures


def test_report_numbers_match_the_data(tmp_path, ai_says):
    ai_says({"suggestions": [{"action": "Check Oman", "reason": "It fell.", "based_on": ["F3"]}]})
    table, quality, analysis, cleaned = load("sales_orders.csv")
    story = with_ai(readable(analysis, quality), "")
    text = words(report.write_report(table, quality, analysis, cleaned, [], story, tmp_path / "r.docx"))
    assert f"AED {_short(cleaned.df['revenue'].sum())}" in text and "1,203" in text   # key-figure tiles
    assert "Check Oman" in text and "ideas, not advice" in text and llm.active().name in text
    assert "165, 737, 759" in text                 # problems a person must decide about


def test_report_layout(tmp_path, ai_says):
    """Page 1 says what needs attention; findings are numbered figures; AI text has its evidence in the appendix."""
    ai_says({"insights": [{"finding": "F1", "heading": "Growth came from more orders",
                           "text": "Revenue rose 26% because there were 27% more orders."}]})
    table, quality, analysis, cleaned = load("sales_orders.csv")
    story = with_ai(readable(analysis, quality), "")
    path = report.write_report(table, quality, analysis, cleaned, build_charts(quality, analysis, cleaned), story,
                               tmp_path / "r.docx")
    text = words(path)
    assert "Needs attention" in text and "Oman" in text.split("Needs attention")[1].split("Key findings")[0]
    assert "Figure 1." in text and "Figure 2." in text
    assert "The evidence behind each explanation" in text and "Growth came from more orders" in text
    assert "Orders with no problem" in text and "Please check these" in text and "Handled automatically" in text
    footer = "".join(p.text for p in Document(str(path)).sections[0].footer.paragraphs)
    assert "Sales orders: management report" in footer


def test_plain_english_wording():
    _, quality, analysis, _ = load("sales_orders.csv")
    titles = " | ".join(f.title for f in readable(analysis, quality))
    assert "goes with" not in titles and "depends on" not in titles and "row(s)" not in titles
    _, quality, analysis, _ = load("targets_2025.xlsx")
    titles = [f.title for f in analysis.findings]
    assert "UAE rises 79% from Q1 to Q4" in titles and not any(".0K" in f.detail for f in analysis.findings)


@pytest.mark.parametrize("name", ["sales_orders.csv", "targets_2025.xlsx"])
def test_every_chart_can_be_drawn_for_word(name):
    _, quality, analysis, cleaned = load(name)
    for chart in build_charts(quality, analysis, cleaned):
        assert to_png(chart.figure).startswith(b"\x89PNG"), chart.title


def test_private_files_get_a_report_without_sending_anything(monkeypatch, tmp_path, capsys):
    (tmp_path / "private.csv").write_text("person_id,salary\n" + "\n".join(f"P{i},{100 + i}" for i in range(40)))
    monkeypatch.setattr(config, "REPORTS_DIR", tmp_path)
    monkeypatch.setattr(llm, "chat", lambda *a: pytest.fail("AI was called"))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    monkeypatch.setattr(sys, "argv", ["report", str(tmp_path / "private.csv")])
    report.main()
    assert "Nothing was sent" in capsys.readouterr().out and (tmp_path / "private.docx").exists()


def test_relationship_charts_show_the_findings_numbers():
    """The first and last bars must be the averages the sentence quotes (both compare rows within each group)."""
    _, quality, analysis, cleaned = load("sales_orders.csv")
    charts = [c for c in build_charts(quality, analysis, cleaned) if c.finding and c.finding.kind == "relationship"]
    assert len(charts) >= 2
    for chart in charts:
        bars = chart.table.iloc[:, 1]
        facts = chart.finding.facts
        assert bars.iloc[0] == pytest.approx(facts["average_at_low_end"], rel=0.01), chart.title
        assert bars.iloc[-1] == pytest.approx(facts["average_at_high_end"], rel=0.01), chart.title


def test_dark_charts_keep_the_light_ones_unchanged():
    """The app shows charts on a dark background; the Word report still gets the light originals."""
    from analyst.charts import DARK, SURFACE, for_dark
    _, quality, analysis, cleaned = load("sales_orders.csv")
    for chart in build_charts(quality, analysis, cleaned):
        light = chart.figure.to_json()
        dark = for_dark(chart.figure)
        assert chart.figure.to_json() == light                        # original untouched
        assert dark.layout.paper_bgcolor == DARK[SURFACE] and dark.layout.font.color == "#efefef"
        assert "#257de0" not in dark.to_json().lower()
