# AI Data Analyst

Upload a CSV or Excel file and get a data-quality check, exploratory analysis, charts, answers in
plain English (with the SQL and Python behind them) and a management report.

**Status:** Phase 0 of 6 (setup and sample data). See the roadmap below.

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

## Roadmap

- [x] 0. Setup and sample data
- [ ] 1. Load files and check data quality (no AI)
- [ ] 2. Exploratory analysis and charts (no AI)
- [ ] 3. AI layer: questions in plain English, SQL and Python
- [ ] 4. Insights and management report (Word)
- [ ] 5. Streamlit app
- [ ] 6. Testing, evaluation and deployment
