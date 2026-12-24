"""AI Data Analyst: the app. UI only; the logic is in analyst/.

Run:  .venv/bin/streamlit run app.py
"""

import hashlib
import os
import re
import tempfile
from pathlib import Path

import pandas as pd
import streamlit as st

import config

st.set_page_config(page_title="AI Data Analyst", page_icon="📊", layout="wide")

# On Streamlit Cloud the keys are in the app's Secrets; locally they're in .env (loaded by analyst.llm)
try:
    for provider in config.PROVIDERS.values():
        if provider["key"] in st.secrets:
            os.environ[provider["key"]] = st.secrets[provider["key"]]
except FileNotFoundError:
    pass

from analyst import llm
from analyst.ask import answer_question, python_version, sends_data_out
from analyst.charts import build_charts, for_dark
from analyst.database import Database
from analyst.eda import analyse_report
from analyst.export import FILL_LABELS, Fill, cleaned_excel, fill_methods, fill_missing, fillable
from analyst.insights import (capital, column_label, describe, humanise, readable, row_noun, split_key, with_ai,
                              without_ai)
from analyst.loader import LoadError, load_table, sheet_names
from analyst.quality import check_quality
from analyst.report import context, write_report

state = st.session_state
SAMPLES = {"Sales orders (messy on purpose)": "sales_orders.csv", "Sales targets (report-style)": "targets_2025.xlsx"}
EXAMPLES = ["Which region grew fastest from 2024 to 2025?", "Who are the top 5 customers by revenue?",
            "What is the average rating for each region?"]
ICONS = {"high": "🔴 high", "medium": "🟠 medium", "low": "🟡 low", "info": "⚪ info"}
ACTIONS = {"fixed": "✅ corrected", "left out": "➖ left out", "kept": "👀 please check"}


# --- Opening a file ---------------------------------------------------------------

def open_file(name: str, data: bytes, is_sample: bool, sheet: str | None = None) -> None:
    """Read, check and analyse a file, and keep the result for this visitor only.

    The upload exists on disk just long enough to be read. st.cache_data isn't used for it, because
    that cache is shared between visitors.
    """
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / Path(name).name
        path.write_bytes(data)
        sheets = sheet_names(path)
        table = load_table(path, sheet)
    report = check_quality(table)
    analysis, cleaned = analyse_report(report)
    state.file = {"name": name, "data": data, "is_sample": is_sample, "sheets": sheets, "table": table, "report": report,
                  "analysis": analysis, "cleaned": cleaned, "db": Database.from_report(report, cleaned) if analysis else None,
                  # Identifies this file and sheet. Permission to send is stored under it, so it never carries over.
                  "id": hashlib.sha256(data + (table.sheet or "").encode()).hexdigest()[:16]}
    state.answers, state.word = [], None


def try_to_open(*args, **kwargs) -> None:
    try:
        open_file(*args, **kwargs)
    except LoadError as e:
        st.error(str(e))


@st.cache_data(ttl=60, show_spinner=False)
def model_options() -> list[str]:
    """Local models only appear when Ollama is running, which is never the case on a hosted server, and cloud
    models only when their service's key is set. With no key at all, they all stay, so choosing one explains
    how to add a key."""
    local = llm.ollama_available()
    usable = [label for label, (backend, _) in config.MODEL_CHOICES.items()
              if (backend == "ollama" and local) or (backend != "ollama" and llm.has_key(backend))]
    if any(config.MODEL_CHOICES[label][0] != "ollama" for label in usable):
        return usable
    return [label for label, (backend, _) in config.MODEL_CHOICES.items() if backend != "ollama" or local]


def may_send() -> bool:
    """May the AI see this file? Yes for the made-up samples, for a local model, or with the visitor's permission."""
    file = state.file
    return file["is_sample"] or not sends_data_out() or bool(state.get(f"allow_{file['id']}"))


def safe(text: str) -> str:
    """Show text from the data or the AI literally. Otherwise a cell could add links or hidden pictures to the page."""
    return re.sub(r"([\\`*_{}\[\]()#+\-.!|~<>$:])", r"\\\1", text)


def fill_choices(file: dict, report, cleaned) -> dict[str, Fill]:
    """Let the visitor choose how to fill each column's empty cells. Off unless chosen; for the download only."""
    empty, fills = fillable(cleaned), {}
    if not empty:
        return fills
    kinds = {c.name: c.kind for c in report.columns}
    with st.expander("Fill in empty cells (in the download only)"):
        st.caption("Filling is a guess, so nothing is filled unless you choose it. Filled cells are purple in the Excel "
                   "file and listed on its Changes sheet. The analysis, charts and report keep using only the real "
                   "values. ID and date columns can't be filled: a guessed ID or date is never right.")
        for column, count in empty.items():
            left, right = st.columns([2, 3])
            method = left.selectbox(f"{column}: {count:,} empty", ["leave"] + fill_methods(kinds[column]),
                                    format_func=lambda m: "Leave empty" if m == "leave" else FILL_LABELS[m],
                                    key=f"fill_{file['id']}_{column}")
            if method == "leave":
                continue
            fill = Fill(method, right.text_input("Value", key=f"fill_value_{file['id']}_{column}") if method == "value" else "")
            try:
                _, done = fill_missing(cleaned, {column: fill})
            except ValueError as e:
                right.error(safe(str(e)))
                continue
            if done:
                fills[column] = fill
                right.caption(safe(done[0].what))
    return fills


# --- Sidebar ------------------------------------------------------------------------

with st.sidebar:
    st.title("📊 AI Data Analyst")
    upload = st.file_uploader("Your data", type=[e.lstrip(".") for e in sorted(config.SUPPORTED_EXTENSIONS)], key="upload",
                              help="CSV, Excel (.xlsx), or a Python file with data typed into it (read, never run). Up to 50 MB; "
                                   ".py up to 5 MB.")
    if upload and state.get("upload_id") != upload.file_id:
        state.upload_id = upload.file_id
        state.pop("file", None)
        with st.spinner("Reading and checking…"):
            try_to_open(upload.name, upload.getvalue(), is_sample=False)
    st.caption(f"PDFs, Word files or notes? Use the [Knowledge Assistant]({config.KNOWLEDGE_ASSISTANT_URL}), "
               "which answers questions about documents with citations.")
    st.caption("or try made-up data:")
    for label, name in SAMPLES.items():
        if st.button(label, width="stretch"):
            with st.spinner("Reading and checking…"):
                try_to_open(name, (config.SAMPLES_DIR / name).read_bytes(), is_sample=True)

    st.divider()
    options = model_options()
    llm.use(st.selectbox("🤖 AI model", options, key="model", help="Used only in the Ask and Report tabs"))
    if "file" in state and not state.file["is_sample"]:
        if sends_data_out():
            st.toggle("Let the AI see this file", key=f"allow_{state.file['id']}",
                      help="Needed for questions and AI-written text. It resets when you open another file or sheet.")
            st.caption("When on, parts of your data go to the service that hosts the model (OpenRouter or Groq) and the "
                       "company that made it. If it's busy, another free cloud model steps in. What's sent: column names, "
                       "example values, findings, your questions and their results. For a small file, that can add up to most of it.")
        else:
            st.caption("🔒 This model runs on this computer, so your data stays here.")

if "file" not in state:
    st.header("Turn a spreadsheet into answers")
    st.write("Open a CSV, Excel or Python file on the left. You'll get a data-quality check, findings with charts, answers to "
             "questions in plain English, and a management report in Word.")
    st.info("Checking and charts use no AI. The AI only sees your file if you allow it.", icon="🔒")
    st.stop()

file = state.file
table, report, analysis, cleaned = file["table"], file["report"], file["analysis"], file["cleaned"]


# --- Header ---------------------------------------------------------------------------

st.header(file["name"])
part = "Table" if file["name"].lower().endswith(".py") else "Sheet"   # a .py file's tables act like sheets
if len(file["sheets"]) > 1:
    chosen = st.selectbox(part, file["sheets"], index=file["sheets"].index(table.sheet), key=f"sheet_{file['id']}")
    if chosen != table.sheet:
        try:
            open_file(file["name"], file["data"], file["is_sample"], chosen)
        except LoadError as e:
            st.warning(f"{chosen}: {e}")
            st.stop()
        st.rerun()
if analysis is None:
    st.info(report.notes[0] + (f" Choose another {part.lower()} above." if len(file["sheets"]) > 1 else ""))
    st.stop()

quality_tab, explore_tab, ask_tab, report_tab = st.tabs(["🧹 Data quality", "📈 Explore", "💬 Ask", "📄 Report"])


# --- Data quality -----------------------------------------------------------------------

with quality_tab:
    problems = [i for i in report.issues if i.severity != "info"]
    a, b, c = st.columns(3)
    a.metric("Rows" if cleaned else "Line items", f"{report.rows:,}")
    b.metric("Without a problem", f"{report.score}%")
    c.metric("Kinds of problem", len(problems))
    for note in table.notes + report.notes:
        st.caption(f"ℹ️ {note}")
    if problems:
        st.subheader("Problems found")
        st.dataframe(pd.DataFrame([{
            "Severity": ICONS[i.severity], "Column": i.column or "whole rows", "Rows": i.count, "Problem": i.message,
            "Suggestion": i.suggestion, "File rows": ", ".join(map(str, i.rows[:20])) + (", …" if i.count > 20 else "")}
            for i in problems]), hide_index=True, width="stretch",
            column_config={"Problem": st.column_config.TextColumn(width="large"), "Suggestion": st.column_config.TextColumn(width="large")})
    else:
        st.success("No problems found.")
    if cleaned and cleaned.changes:
        st.subheader("What was done about them")
        st.caption("On a copy. Your file is unchanged.")
        st.dataframe(pd.DataFrame([{"Action": ACTIONS[c.action], "Column": c.column or "whole rows", "Rows": len(c.rows),
                                    "What": c.what} for c in cleaned.changes]), hide_index=True, width="stretch")
    if cleaned:
        fills = fill_choices(file, report, cleaned)
        stem = Path(file["name"]).stem
        left, right = st.columns(2)
        # Built only when clicked (a callable), so a big file doesn't slow down every click on the page
        left.download_button("Download the cleaned data (Excel, changes highlighted)",
                             lambda t=table, c=cleaned, f=dict(fills): cleaned_excel(t, c, f), f"{stem}_cleaned.xlsx",
                             "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", type="primary",
                             on_click="ignore", width="stretch")
        right.download_button("Download as CSV" + (" (without filling, like the analysis)" if fills else ""),
                              cleaned.df.to_csv(index_label="file_row").encode("utf-8-sig"), f"{stem}_cleaned.csv",
                              "text/csv", on_click="ignore", width="stretch")
        st.caption("The Excel file colours every changed cell (green fixed, red left out, yellow please check, purple "
                   "filled) and lists each change with its original value.")
    with st.expander("See the data" + (" after cleaning" if cleaned else "")):
        st.dataframe(cleaned.df.head(500) if cleaned else report.statement.lines, width="stretch")


# --- Explore ------------------------------------------------------------------------------

with explore_tab:
    st.subheader("Findings")
    findings = readable(analysis, report)
    if not findings:
        st.write("No pattern was strong enough to report.")
    for f in findings:
        st.markdown(f"**{safe(f.title)}**  \n{safe(f.detail)}")
    charts = build_charts(report, analysis, cleaned)
    names = {c.name: column_label(c.name) for c in report.columns}
    if charts:
        st.subheader("Charts")
    for n, chart in enumerate(charts):
        with st.container(border=True):
            st.markdown(f"**{safe(capital(humanise(chart.title, names, row_noun(report))))}**")
            st.plotly_chart(for_dark(chart.figure), theme=None, width="stretch", key=f"chart_{n}", config={"displayModeBar": False})
            with st.expander("Show the numbers"):
                st.dataframe(chart.table, hide_index=True)


# --- Ask ------------------------------------------------------------------------------------

def ask(question: str) -> None:
    with st.spinner("Writing a query and running it… Free models can take up to a minute."):
        try:
            state.answers.insert(0, {"answer": answer_question(question, file["db"]), "python": None, "model": llm.answered_by()})
        except llm.LLMUnavailable as e:
            st.error(str(e))


def show_answer(n: int, entry: dict) -> None:
    answer = entry["answer"]
    key = len(state.answers) - n      # newest first, so count from the oldest to keep keys stable
    st.markdown(f"**{safe(answer.question)}**")
    (st.markdown if answer.answered else st.warning)(safe(answer.text))
    if answer.result is not None and not answer.result.table.empty:
        st.dataframe(answer.result.table, hide_index=True)
    if answer.notes:
        with st.expander(f"⚠️ Know before you rely on it ({len(answer.notes)})"):
            for note in answer.notes:
                st.markdown(f"- {safe(note)}")
    if answer.sql:
        with st.expander("How it was computed (SQL and Python)"):
            st.code(answer.sql, language="sql")
            if answer.answered and entry["python"] is None and \
                    st.button("Write it in Python too", key=f"python_{key}", disabled=not may_send(), help="Uses one more AI request"):
                try:
                    with st.spinner("Writing…"):
                        entry["python"] = python_version(answer, file["db"])
                except llm.LLMUnavailable as e:
                    st.error(str(e))
            if entry["python"]:
                code, warnings = entry["python"]
                for warning in warnings:
                    st.warning(warning)
                st.code(code, language="python")
                st.caption("Not run or tested. Load the cleaned data (Data quality tab) as `df` first: "
                           "`df = pd.read_csv('…_cleaned.csv')`" if cleaned else "Not run or tested.")
                st.download_button("Download the code", code, "analysis.py", "text/x-python", key=f"download_{key}", on_click="ignore")
    st.caption(f"Query and wording by {entry['model']}. The result was computed by the database.")


with ask_tab:
    allowed = may_send()
    if not allowed:
        st.info("To ask questions, switch on **Let the AI see this file** on the left. Nothing has been sent.", icon="🔒")
    with st.form("question", clear_on_submit=True):
        question = st.text_input("Ask about this data", placeholder="Which region sold the most?", disabled=not allowed)
        sent = st.form_submit_button("Ask", type="primary", disabled=not allowed)
    if file["name"] == "sales_orders.csv" and file["is_sample"]:
        for column, example in zip(st.columns(len(EXAMPLES)), EXAMPLES):
            if column.button(example, width="stretch"):
                question, sent = example, True
    if sent and question.strip() and allowed:
        ask(question)
    for n, entry in enumerate(state.answers):
        with st.container(border=True):
            show_answer(n, entry)
    with st.expander("What the AI sees"):
        st.caption("This description, your question and the query result. The AI writes the query; the database runs it here.")
        st.code(file["db"].describe(), language=None)


# --- Report -----------------------------------------------------------------------------------

def make_report(use_ai: bool) -> None:
    about = context(table, report, analysis)
    story = with_ai(findings, about) if use_ai else without_ai(findings)
    with tempfile.TemporaryDirectory() as folder:
        # Fresh charts, because writing the report changes their labels
        path = write_report(table, report, analysis, cleaned, build_charts(report, analysis, cleaned), story, Path(folder) / "report.docx")
        state.word = {"story": story, "bytes": path.read_bytes()}


with report_tab:
    st.write("A Word document with a summary, key findings with charts, and the state of the data.")
    use_ai = st.checkbox("Let the AI write explanations and suggestions", value=allowed, disabled=not allowed, key=f"use_ai_{file['id']}_{allowed}",
                         help=None if allowed else "Switch on “Let the AI see this file” on the left first")
    if allowed:
        with st.expander("What the AI sees"):
            st.code(f"{context(table, report, analysis)}\n{describe(findings, split_key(findings)[0])}", language=None, wrap_lines=True)
    if st.button("Create the report", type="primary"):
        with st.spinner("Writing the report… With AI this can take up to a minute."):
            try:
                make_report(use_ai and allowed)
            except llm.LLMUnavailable as e:
                st.error(f"{e}\n\nYou can still create the report without AI.")
    if state.word:
        story = state.word["story"]
        st.download_button("Download the report (Word)", state.word["bytes"], f"{Path(file['name']).stem} report.docx",
                           "application/vnd.openxmlformats-officedocument.wordprocessingml.document", on_click="ignore")
        if story.model:
            st.warning("The AI wrote parts of this. Its numbers were checked, its explanations weren't. Read it before you send it.")
        with st.container(border=True):
            st.markdown("**Summary**\n\n" + "\n".join(f"- {safe(s)}" for s in story.summary))
            if story.suggestions:
                st.markdown("**Suggestions to discuss**\n\n" + "\n".join(f"- {safe(f'{s.action}. {s.reason}')}" for s in story.suggestions))
        if story.dropped:
            with st.expander(f"AI text that was left out ({len(story.dropped)})"):
                for text in story.dropped:
                    st.markdown(f"- {safe(text)}")
