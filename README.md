# AI Data Analyst

Upload a CSV or Excel file and get a data-quality check, exploratory analysis, charts, answers in
plain English (with the SQL and Python behind them) and a management report.

**Status:** Phase 2 of 6 done (quality check, cleaning, analysis and charts). See the roadmap below.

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
cp .env.example .env        # then add your free key from https://openrouter.ai/keys (needed from Phase 3)
.venv/bin/pytest
```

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
| Numbers | stored as text, negative, above 100%, slipped decimal points, unusually large |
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

## Roadmap

- [x] 0. Setup and sample data
- [x] 1. Load files and check data quality (no AI)
- [x] 2. Exploratory analysis and charts (no AI)
- [ ] 3. AI layer: questions in plain English, SQL and Python
- [ ] 4. Insights and management report (Word)
- [ ] 5. Streamlit app
- [ ] 6. Testing, evaluation and deployment
