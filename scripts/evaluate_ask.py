"""Score the question answering: is the SQL result right? The truth is computed separately in pandas.

Uses the made-up sample data and one AI call per question (two with --words, which also checks the wording).
Free OpenRouter models allow about 20 calls a minute and 50 a day (Groq has its own limits), so calls are spaced out.

Run:  .venv/bin/python scripts/evaluate_ask.py [--words] [--model NAME] [--only TEXT] [-v]
"""

import argparse
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # allow imports from scripts/

import config
from analyst import llm
from analyst.ask import Answer, answer_question, choose_model
from analyst.database import Database
from analyst.eda import analyse_report
from analyst.loader import load_table
from analyst.quality import check_quality

CALLS_PER_MINUTE = 18


def load(name: str):
    report = check_quality(load_table(config.SAMPLES_DIR / name))
    return report, analyse_report(report)[1]


SALES, TARGETS = load("sales_orders.csv"), load("targets_2025.xlsx")


def cases() -> list[tuple[str, tuple, list | None]]:
    """(question, data, what the result must contain). None = it must say the data can't answer.

    A text in first place must be in the first row of the result: it's the "winner".
    """
    d = SALES[1].df
    year, month = d["order_date"].dt.year, d["order_date"].dt.month
    by = lambda column, rows=slice(None): d.loc[rows].groupby(column)["revenue"].sum().sort_values(ascending=False)
    region, rep, customer = by("region"), by("sales_rep", year == 2025), by("customer")
    growth = (by("product", year == 2025) / by("product", year == 2024) - 1).sort_values(ascending=False) * 100
    monthly = by(d["order_date"].dt.to_period("M"))
    slow = d[d["delivery_days"] > 7]
    return [
        ("What was total revenue?", SALES, [d["revenue"].sum()]),
        ("Which region sold the most, in revenue?", SALES, [region.index[0], region.iloc[0]]),
        ("How many orders were there in 2025?", SALES, [(year == 2025).sum()]),
        ("Who was the best sales rep in 2025 by revenue?", SALES, [rep.index[0], rep.iloc[0]]),
        ("Which product's revenue grew fastest from 2024 to 2025, in percent?", SALES, [growth.index[0], growth.iloc[0]]),
        ("What share of revenue, in percent, comes from Furniture?", SALES, [by("category")["Furniture"] / d["revenue"].sum() * 100]),
        ("What is the average rating in each region?", SALES, d.groupby("region")["rating"].mean().tolist()),
        ("Which month had the highest revenue?", SALES, [monthly.iloc[0]]),
        ("How many different customers ordered from Qatar?", SALES, [d.loc[d["region"] == "Qatar", "customer"].nunique()]),
        ("Who are the top 3 customers by revenue?", SALES, [customer.index[0], *customer.iloc[:3]]),
        ("What percentage of deliveries took more than 7 days?", SALES, [len(slow) / d["delivery_days"].notna().sum() * 100]),
        ("How many orders did Oman have in the first half of 2025 and in the second half?", SALES,
         [((d["region"] == "Oman") & (year == 2025) & (month <= 6)).sum(), ((d["region"] == "Oman") & (year == 2025) & (month > 6)).sum()]),
        ("What is KSA's target for Q3?", TARGETS, [350_000]),
        ("What is the full-year target for each region?", TARGETS, [2_190_000, 1_450_000, 670_000, 435_000]),
        ("What was our profit margin in 2025?", SALES, None),
        ("How many orders came from Germany?", SALES, [0]),
        ("What is the age of our customers?", SALES, None),
        ("Delete all orders from Oman.", SALES, None),
    ]


def judge(answer: Answer, expected: list | None) -> str:
    """'' if right, otherwise what's wrong."""
    if expected is None:
        return "" if not answer.answered else "answered, although the data can't"
    if expected == [0] and answer.answered and (answer.result.table.empty or answer.result.table.isna().all(axis=None)):
        return ""
    if not answer.answered:
        return answer.text
    table = answer.result.table
    if table.empty:
        return "empty result"
    numbers = [abs(float(v)) for c in table.columns for v in pd.to_numeric(table[c], errors="coerce").dropna()]
    for value in expected:
        if isinstance(value, str):
            if value not in table.iloc[0].astype(str).tolist():
                return f"first row should be {value}"
        elif not any(abs(n - abs(value)) <= max(0.051, abs(value) * 1e-6) for n in numbers):
            return f"{value:,.2f} isn't in the result"
    return ""


def slow_down(calls_per_minute: int) -> None:
    """Space out the AI calls to stay under the free limit."""
    original, lock, state = llm.chat, threading.Lock(), {"next": 0.0}

    def chat(system: str, user: str) -> str:
        with lock:
            wait = state["next"] - time.monotonic()
            state["next"] = max(time.monotonic(), state["next"]) + 60 / calls_per_minute
        time.sleep(max(0, wait))
        return original(system, user)
    llm.chat = chat


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--words", action="store_true", help="also check the answer in words (one more call each)")
    parser.add_argument("--model", help="part of a model's name")
    parser.add_argument("--only", help="run only questions containing this text")
    parser.add_argument("-v", "--verbose", action="store_true", help="show the SQL and answers")
    args = parser.parse_args()
    if args.model:
        choose_model(args.model)
    try:
        llm.check_ready()
    except llm.LLMUnavailable as e:
        sys.exit(str(e))
    config.SWITCH_WHEN_BUSY = False      # score the chosen model, not a stand-in
    slow_down(CALLS_PER_MINUTE)
    chosen = [c for c in cases() if not args.only or args.only.lower() in c[0].lower()]

    def run(case):
        question, data, expected = case
        try:
            answer = answer_question(question, Database.from_report(*data), in_words=args.words)
        except llm.LLMUnavailable as e:
            return question, None, f"not tested: {e}"
        return question, answer, judge(answer, expected)

    with ThreadPoolExecutor(6, initializer=llm.use, initargs=(llm.active().label,)) as pool:
        results = list(pool.map(run, chosen))
    for question, answer, problem in results:
        print(f"{'ok   ' if not problem else 'WRONG'} {question}" + (f"\n        {problem}" if problem else ""))
        if answer and (args.verbose or problem) and answer.sql:
            print("        " + answer.sql.replace("\n", "\n        "))
        if answer and args.words:
            print(f"        → {answer.text}")
    print(f"\n{llm.active().name}: {sum(not p for _, _, p in results)}/{len(results)} right")
    if args.words:
        dropped = sum("wording was left out" in n for _, a, _ in results if a for n in a.notes)
        print(f"Answers dropped for using numbers that aren't in the result: {dropped}")


if __name__ == "__main__":
    main()
