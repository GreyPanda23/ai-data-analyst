# AI Data Analyst

Upload a CSV, Excel or Python file and get a data-quality check, exploratory analysis, charts, answers in
plain English (with the SQL and Python behind them) and a management report.

**Live app:** https://ai-data-analyst-b5xopjcjsmtqpydyrdtdes.streamlit.app/ (hosted on Streamlit Community Cloud; try it with the built-in sample data)

**Companion app:** [Personal AI Knowledge Assistant](https://github.com/GreyPanda23/ai-knowledge-assistant) answers questions
about documents (PDF, Word, notes) with citations. It sends spreadsheet calculations here, because this app computes them from
every row.

![The Ask tab: a question in plain English, the answer and the table behind it](docs/ask.png)

| Data quality | Explore |
|---|---|
| ![List of problems found in the sample file](docs/quality.png) | ![Chart of Oman's orders with the month they dropped](docs/explore.png) |

*Screenshots show the made-up sample data.*

## The main idea: the AI never calculates

Language models make arithmetic mistakes on tables, so the work is split:

- **Python (pandas) computes** every number: missing values, outliers, totals, trends.
- **The AI does the language**: it writes SQL and Python, explains the computed facts and drafts the report.
- **Generated SQL runs** on a read-only copy of the data. **Generated Python is shown, not run.**

## Setup

```bash
git clone https://github.com/GreyPanda23/ai-data-analyst.git
cd ai-data-analyst
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env        # then add your free keys: https://openrouter.ai/keys and, optionally, https://console.groq.com/keys
.venv/bin/pytest
```

## Run the app

```bash
.venv/bin/streamlit run app.py
```

Open a file (or the made-up sample) and use the tabs: **Data quality**, **Explore**, **Ask** and **Report**.
Everything below also works from the command line.

The AI can't see a file you upload until you switch on **Let the AI see this file**. The switch resets for every new
file and sheet. Checking, charts and the report without AI text work with it off.

## Sample data

Everything in `samples/` is made up. Zephyra Trading is a fictional company.

| File | What it is |
|---|---|
| `sales_orders.csv` | Two years of orders (1,215 rows) with 15 kinds of problem planted on purpose |
| `targets_2025.xlsx` | A small sheet laid out for people: title rows above the header and a total row |
| `answer_key.json` | Every planted problem with its order IDs, the correct totals and the patterns to find |

The answer key lets us measure whether the tool finds each problem, instead of judging by eye.
One order is unusually large but real, to check that outliers aren't treated as mistakes automatically.

Recreate the files with `.venv/bin/python scripts/make_sample_data.py` (same output every time).

Put your own files in `data/`. That folder is git-ignored, so they never reach GitHub.

## Check a file's quality

```bash
.venv/bin/python -m analyst.quality samples/sales_orders.csv
.venv/bin/python -m analyst.quality data/my_file.xlsx --sheet "Sheet1"
```

It lists every problem with its severity, the row numbers in your file and a suggested fix. Your file is never changed.

| Looks for | Examples |
|---|---|
| Missing values | empty cells, `N/A`, `-`, `unknown` |
| Duplicates | copied rows, one ID used for two orders |
| Mixed spellings | `UAE` / `U.A.E.` / `United Arab Emirates`, possible typos |
| Dates | mixed formats, 30 February, dates in the future, unclear day/month order |
| Numbers | stored as text, negative, above 100%, ratings above their scale (a 9 when the rest are 1–5), slipped decimal points, unusually large |
| Broken rules | finds that revenue = units × price × (1 − discount) by itself, then lists rows that don't fit |

**How well does it work?** `scripts/evaluate_quality.py` plants 15 kinds of problem (332 rows) in generated data.
It finds all of them, with no false alarms, in the sample file and in 5 freshly generated ones.
The checks were written with these kinds of problem in mind, so expect real files to contain some it misses.

Known limits: names that mean the same but look different (like KSA / Saudi Arabia) are only matched if they're
listed in `ALIASES` in `config.py`, and "unusual" doesn't always mean "wrong", so some findings need your judgement.

## Analyse a file

```bash
.venv/bin/python -m analyst.eda samples/sales_orders.csv
.venv/bin/python -m analyst.eda data/my_model.xlsx --sheet "P&L"
open reports/sales_orders.html
```

It prints the findings and writes an interactive HTML report to `reports/` (git-ignored, works offline).

**Two kinds of sheet are recognised:**
- **Raw data** (one row per order, customer or event) is cleaned on a copy first, and every change is logged as
  *fixed* (safe), *left out* (wrong, right value unknown) or *kept* (a person should decide). Then: growth, seasons,
  groups that suddenly changed, relationships, differences between groups, and outliers.

  In the app, **Download the cleaned data (Excel)** gives the cleaned copy with every changed cell coloured
  (green fixed, red left out, yellow please check), a comment with its original value and the reason, and a *Changes*
  sheet listing each change as original → new value. You can also **fill in empty cells** per column (median, average,
  most common value, "Unknown" or a value you type). Filling is a guess, so it's off unless you choose it, it's marked
  in purple, and it goes into the download only: the analysis, charts and report keep using the real values. ID and
  date columns can't be filled. 200,000 rows take about 15 seconds.
- **Report-style sheets** (like a P&L, with a column per year) are read with their headings and totals. Totals are
  checked against their parts. Then: growth, turning points and what each total is made of.

**Finding real patterns, not lucky ones.** Compare enough columns and something will look striking by chance.
`scripts/evaluate_analysis.py` tests both sides. On datasets not used for tuning:

| Test | Result |
|---|---|
| Planted patterns found, 40 datasets with 6 patterns each | 234 of 240 |
| of which: the Q4 peak | 40 of 40 |
| of which: Oman's drop, dated within two months | 34 of 40 |
| Shifts reported in those datasets that weren't planted | 2 |
| False discoveries in 100 shuffled datasets (no real patterns) | 1 (a season) |

Known limits: growth needs two years of data, the month given for a sudden change is an estimate, and a
relationship between two columns never proves that one causes the other.

## Ask a question

```bash
.venv/bin/python -m analyst.ask samples/sales_orders.csv "Which region grew fastest from 2024 to 2025?"
.venv/bin/python -m analyst.ask samples/sales_orders.csv "Who are the top 3 customers?" --python
```

1. The AI gets a description of the table (column names, ranges, example values) and writes SQL.
2. The SQL runs in DuckDB on a locked copy in memory: one `SELECT` only, no access to files or the internet.
   If it fails, the AI sees the error and corrects it.
3. The AI puts the result into words. If it uses a number that isn't in the result, its wording is thrown away.
4. You see the answer, the table, the SQL, and any data problems in the columns that were used.

`--python` adds the same analysis in pandas. That code is shown but **never run**: AI-written Python could do
anything on your computer.

**Privacy.** With a cloud model, the table description, your question and the query result go to the service that hosts
the model (OpenRouter or Groq) and the company that made it. For files outside `samples/` the tool shows what it would send and asks first.
`--model llama` keeps everything on your computer (needs [Ollama](https://ollama.com); less accurate).

**Accuracy.** `scripts/evaluate_ask.py` asks 18 questions and compares the results with answers computed
separately in pandas. They include 3 that can't or mustn't be answered, like "What was our profit margin?" without
any cost data. GLM 5.3 got 18 of 18 in one run. GPT-OSS 120B on
Groq got 14 of 18: it added up January of both years for "which month", assumed a total row that isn't there, and
counted distinct order IDs where the check counts rows. In the report it also wrote "delivery times reduce ratings",
a cause the data can't show, so Groq is the last model tried when the chosen one is busy. These are clear questions about a tidy table, so check the SQL when an
answer matters. The number check catches made-up numbers, but not a real number attached to the wrong thing.

## Write a management report

```bash
.venv/bin/python -m analyst.report samples/sales_orders.csv
.venv/bin/python -m analyst.report data/my_model.xlsx --sheet "P&L" --no-ai    # nothing leaves your computer
```

Writes a Word document to `reports/`:
- **Page 1:** key-figure tiles, a short summary, what needs attention (falls, unusual rows, points to check) and the
  AI's suggestions.
- **Key findings:** each one as a headline, a sentence or two and a numbered chart. Smaller findings go into an
  "Other observations" table.
- **How good is the data?** A scorecard, the points a person should check (with file rows), and what was fixed
  automatically.
- **Appendix:** how the report was made and, with AI, the computed evidence behind each explanation.

The code chooses the findings and supplies every number; the AI explains them and suggests next steps. Each piece of AI
text must name the findings it's based on, and is removed if it contains a number they don't have. Compare each
explanation with its evidence in the appendix. `--no-ai` leaves out the explanations and suggestions.

**Read it before you send it.** The check can't catch a correct number with a wrong explanation. While testing, the
AI once wrote "regions with longer delivery times have lower ratings" when the finding was about orders *within* a region.

## Hosting on Streamlit Community Cloud

1. Sign in at [share.streamlit.io](https://share.streamlit.io) with GitHub and choose **Create app**.
2. Repository `GreyPanda23/ai-data-analyst`, branch `main`, main file `app.py`.
3. Under **Advanced settings**, pick Python **3.12** and add this to **Secrets** (with quotes):
   ```toml
   OPENROUTER_API_KEY = "sk-or-..."
   GROQ_API_KEY = "gsk_..."      # optional: a second free service, used when OpenRouter is busy
   ```
4. **Deploy.**

On a hosted app, uploads are read on Streamlit's servers, kept in memory for that visit and not saved. Everyone you
invite shares your free OpenRouter and Groq limits. The local Llama model isn't available there. For confidential files, run it locally.

## Tests

```bash
.venv/bin/pytest                                   # 205 tests, no internet or key needed
.venv/bin/python scripts/evaluate_quality.py       # does the check find planted problems?
.venv/bin/python scripts/evaluate_analysis.py      # does the analysis find real patterns, and only those?
.venv/bin/python scripts/evaluate_ask.py           # are the AI's answers right? (uses about 18 AI requests)
```

## What I learned

1. **Let the AI write and the code calculate.** The AI writes SQL and sentences; a database and pandas do the arithmetic.
2. **Plant the answers first.** With an answer key you can say "15 of 15 found" instead of "looks good".
3. **Test for patterns that aren't there.** My first limits missed real patterns. Looser ones found "patterns" in
   shuffled data. Only measuring both showed where to set them.
4. **Real files break assumptions.** A real financial model made the first version report dozens of false problems,
   because headings and indents looked like missing values and bad spelling.
5. **Compare like with like.** Discount and order size look unrelated until you compare orders of the same product.
6. **Unusual isn't wrong.** A 900-unit order was real; a price 100 times too high wasn't. The tool flags both and says which is which.
7. **Checking numbers isn't checking meaning.** The AI can attach a correct number to a wrong explanation, so a person still has to read it.
8. **Treat AI-written code as untrusted.** SQL runs in a locked copy. Python is only shown.
9. **Ask before sending.** Private files stay private unless you switch the AI on, for each file.
10. **Awkward files find bugs that tidy tests don't.** One crash was the app failing to open its own download.

## Known limits

- Excel files must be `.xlsx`, with one table per sheet. Formulas are read as their last saved values.
- **Python files (`.py`) are read, never run** (`analyst/pyfile.py`). Only data typed into the file at the top level is
  seen: a dict of lists, a list of dicts, a list of rows, or `pd.DataFrame(...)` of those, with numbers, text, None and
  `date(2025, 1, 31)`. Each table can be picked like a sheet, and row numbers are the file's line numbers. Anything the
  code calculates, downloads or reads from another file can't be seen: run the code yourself, save the result with
  `df.to_csv("data.csv", index=False)` and open the CSV. Up to 5 MB.
- The checks know common kinds of problem. Expect real files to contain some they miss.
- Free AI models can be slow or busy. If the chosen one is, the app tries the other cloud models (OpenRouter's and,
  with a key, Groq's) and shows which one answered. At peak times all of them can be busy.
- Tested with up to 200,000 rows, which takes about 9 seconds and 500 MB of memory.

## Roadmap

- [x] 0. Setup and sample data
- [x] 1. Load files and check data quality (no AI)
- [x] 2. Exploratory analysis and charts (no AI)
- [x] 3. AI layer: questions in plain English, SQL and Python
- [x] 4. Insights and management report (Word)
- [x] 5. Streamlit app
- [x] 6. Testing, evaluation and deployment
