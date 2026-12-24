# CLAUDE.md

AI Data Analyst: takes raw CSV/Excel business data and produces data-quality checks, analysis, charts and a report.
This is a learning project (beginner–intermediate), so keep the code simple and readable and explain design choices.

## Hard constraints
- **The LLM never calculates.** Every number comes from pandas or SQL. The LLM writes code and prose from computed facts.
- **Never run LLM-written Python, or uploaded .py files.** Uploaded .py is only parsed with `ast` (`analyst/pyfile.py`):
  never `exec`, `eval`, `import` or `runpy` it. Show LLM-written Python and let the user download it. LLM-written SQL may run, but only read-only, on an in-memory copy.
- **No paid APIs and no Anthropic API key.** Use free OpenRouter and Groq models (`config.PROVIDERS`); keys are in git-ignored `.env`.
- Never print, log or commit the contents of `.env`.
- The user's own files live in `data/` (git-ignored). Never commit them. `samples/` is fictional and is committed.
- Never change the user's data silently: report each problem and every fix applied. An outlier isn't automatically a mistake.
- Filled-in values (`analyst/export.py`) are opt-in per column, marked, and only in the download. Never feed them into
  the analysis, charts, SQL or report. Never fill ID or date columns.
- Target machine: Apple M1, 8 GB RAM.
- Work one phase at a time. Wait for the user's go-ahead before starting the next.

## Conventions
- Python 3.12, venv at `.venv/`. Run things with `.venv/bin/python` / `.venv/bin/pytest`.
- All settings live in `config.py`. Modules in `analyst/` hold the logic; `app.py` is UI only.
- Short docstrings plus comments that explain *why*. Type hints on public functions.
- Unit tests must not need the internet or an API key.
- `samples/answer_key.json` is the truth for tests and evals. Code in `analyst/` must never read it.
- Don't edit files in `samples/` by hand: change `scripts/make_sample_data.py` and re-run it.

- Two layouts: "records" (raw data) and "statement" (P&L-style, `analyst/layout.py`). New checks must handle or skip both.
- Every claim needs a size limit and a chance limit (`MIN_Z`). Check changes against shuffled data, not just planted patterns.
- Findings carry their numbers in `Finding.facts`; the AI layer may only use those.
- All AI calls go through `analyst/llm.py`. AI-written text must pass `grounding.unsupported_numbers` before it's shown.
- **Never send the user's own files to a cloud model without their permission each time**, also when testing. Use `samples/`.
- Word charts are redrawn by `analyst/static_charts.py` (matplotlib). It supports only the bar and line types in `charts.py`; extend both together.
- App: keep each visitor's file in `st.session_state`, never in `st.cache_data` (shared between visitors). Every AI call must
  be behind `may_send()`. Pass text from data or AI through `safe()` before `st.markdown`.
- Charts: colours in fixed order from `charts.SERIES`, never two y-axes, always with a table of the numbers.
  The app is dark (`.streamlit/config.toml`): show charts through `charts.for_dark()`. Word keeps the light originals.

## Commands
- Install: `.venv/bin/pip install -r requirements.txt`
- Test: `.venv/bin/pytest`
- Check a file: `.venv/bin/python -m analyst.quality <file> [--sheet NAME]`
- Score the quality check: `.venv/bin/python scripts/evaluate_quality.py`. Re-run after changing any check.
- Analyse a file: `.venv/bin/python -m analyst.eda <file> [--sheet NAME] [--measure COLUMN]` (writes `reports/*.html`)
- Score the analysis: `.venv/bin/python scripts/evaluate_analysis.py`. Re-run after changing `eda.py` or its limits in `config.py`.
- Ask: `.venv/bin/python -m analyst.ask <file> "question" [--python] [--model llama]`
- Score the answers: `.venv/bin/python scripts/evaluate_ask.py [--words]`. Uses about 18 (36 with --words) of 50 free calls a day.
- Report: `.venv/bin/python -m analyst.report <file> [--sheet NAME] [--no-ai]` (writes `reports/*.docx`, one AI call)
- App: `.venv/bin/streamlit run app.py`
- Recreate sample data: `.venv/bin/python scripts/make_sample_data.py`

## Build phases
0. Setup and sample data (done) · 1. Load + data quality (done) · 2. EDA + charts (done) · 3. AI layer (SQL/Python) (done) ·
4. Insights + Word report (done) · 5. Streamlit app (done) · 6. Testing, eval, deployment (done)
