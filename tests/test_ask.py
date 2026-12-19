"""Question answering with a fake AI: no internet, no key. Real accuracy is measured by scripts/evaluate_ask.py."""

import sys

import pandas as pd
import pytest

import config
from analyst import ask, llm
from analyst.ask import answer_question, extract_code, python_version, review_python
from analyst.clean import Change
from analyst.database import Database, QueryError
from analyst.eda import analyse_report
from analyst.grounding import unsupported_numbers
from analyst.loader import load_table
from analyst.quality import check_quality


@pytest.fixture
def db():
    df = pd.DataFrame({"region": ["UAE", "KSA", "UAE"], "revenue": [100.0, 250.5, None],
                       "day": pd.to_datetime(["2025-01-01", "2025-02-01", None])}, index=pd.Index([2, 3, 4], name="row"))
    return Database(df, [Change("left out", "revenue", [4], "Not a number"), Change("fixed", "region", [2], "spelling"),
                         Change("kept", "day", [3], "Check it")])


@pytest.fixture
def fake_ai(monkeypatch):
    """Replies are given out in order; prompts are kept for checking."""
    state = {"replies": [], "prompts": []}

    def chat(system, user):
        state["prompts"].append(user)
        return state["replies"].pop(0)
    monkeypatch.setattr(llm, "chat", chat)
    return state


# --- The locked database ---

@pytest.mark.parametrize("sql", [
    "DROP TABLE data", "DELETE FROM data", "UPDATE data SET revenue = 0", "INSERT INTO data SELECT * FROM data",
    "SELECT 1; SELECT 2", "COPY data TO 'x.csv'", "SET enable_external_access = true", "ATTACH 'x.db'", "",
    "SELECT * FROM read_csv('/etc/passwd')", "SELECT * FROM read_text('/etc/passwd')", "SELECT * FROM '/etc/passwd'",
    "SELECT * FROM glob('/*')", "SELECT * FROM incoming", "PRAGMA database_list",
])
def test_unsafe_sql_is_refused(db, sql):
    with pytest.raises(QueryError):
        db.query(sql)
    assert db.query("SELECT count(*) AS n FROM data").table["n"][0] == 3


def test_query_keeps_file_rows_and_limits_size(db):
    assert db.query("SELECT file_row FROM data WHERE revenue > 200").table["file_row"].tolist() == [3]
    big = db.query("SELECT * FROM range(5000)")
    assert len(big.table) == config.MAX_RESULT_ROWS and big.total_rows_cut


def test_slow_queries_are_stopped(db, monkeypatch):
    monkeypatch.setattr(config, "SQL_TIMEOUT", 0.2)
    with pytest.raises(QueryError, match="longer than"):
        db.query("SELECT count(*) FROM range(10000000) a, range(1000000) b WHERE a.range * b.range = 7")


def test_statement_becomes_one_row_per_item_and_period():
    report = check_quality(load_table(config.SAMPLES_DIR / "targets_2025.xlsx"))
    db = Database.from_report(report, None)
    assert db.query("SELECT value FROM data WHERE item = 'KSA' AND period = 'Q3'").table["value"][0] == 350_000


# --- Answering ---

def test_answer_with_caveats(db, fake_ai):
    fake_ai["replies"] = ["```sql\nSELECT region, sum(revenue) AS total FROM data GROUP BY 1 ORDER BY 2 DESC;\n```",
                          "KSA sold the most, with 250.5."]
    answer = answer_question("Who sold the most?", db)
    assert answer.text == "KSA sold the most, with 250.5." and answer.result.table["region"][0] == "KSA"
    assert answer.notes == ["revenue: 1 value(s) left out. Not a number."]   # region was fixed; day isn't used


def test_failed_sql_is_sent_back_for_correction(db, fake_ai):
    fake_ai["replies"] = ["SELECT nope FROM data", "SELECT count(*) AS orders FROM data", "There are 3 orders."]
    assert answer_question("How many?", db).text == "There are 3 orders."
    assert "nope" in fake_ai["prompts"][1] and "failed with" in fake_ai["prompts"][1]


def test_gives_up_after_a_few_attempts(db, fake_ai):
    fake_ai["replies"] = ["DROP TABLE data"] * config.SQL_ATTEMPTS
    answer = answer_question("?", db)
    assert not answer.answered and "Only a single SELECT" in answer.notes[0]


def test_says_when_the_data_cannot_answer(db, fake_ai):
    fake_ai["replies"] = ["CANNOT: there are no costs in the table"]
    answer = answer_question("Profit?", db)
    assert not answer.answered and "no costs" in answer.text


def test_made_up_numbers_are_thrown_away(db, fake_ai):
    fake_ai["replies"] = ["SELECT sum(revenue) AS total FROM data", "Revenue was 350.5, up 12% on last year."]
    answer = answer_question("Total?", db)
    assert answer.text == "See the table for the answer." and "12%" in answer.notes[-1]


def test_empty_results_need_no_second_call(db, fake_ai):
    fake_ai["replies"] = ["SELECT * FROM data WHERE region = 'Mars'"]
    assert answer_question("Mars?", db).text == "Nothing in the data matches this question."


# --- Checking numbers in text ---

@pytest.mark.parametrize("text", ["Revenue was AED 4.63 million.", "It rose 25.7% in 2025.", "About 26%.", "4,631,454 in total",
                                  "Fell by 0.3%", "4.6M", "From 2025-07", "46.3 lakh"])
def test_supported_numbers(text):
    assert unsupported_numbers(text, [4631454.25, 0.257, -0.3, "2025-07-01"]) == []


@pytest.mark.parametrize("text, wrong", [("4.7 million", ["4.7 million"]), ("It rose 27%", ["27%"]), ("5 regions", ["5"])])
def test_unsupported_numbers(text, wrong):
    assert unsupported_numbers(text, [4631454.25, 0.257]) == wrong


# --- Python version ---

def test_python_is_returned_but_never_run(db, fake_ai, tmp_path):
    target = tmp_path / "ran.txt"
    fake_ai["replies"] = [f"```python\nimport os\nopen({str(target)!r}, 'w').write('x')\nresult = df\n```"]
    code, warnings = python_version(ask.Answer("q", "", "SELECT 1"), db)
    assert "result = df" in code and not target.exists()
    assert len(warnings) == 2      # the import and open()


def test_python_review():
    assert review_python("import pandas as pd\nresult = df.groupby('a')['b'].sum()") == []
    assert "syntax error" in review_python("result = (")[0]


def test_extract_code():
    assert extract_code("Sure:\n```sql\nSELECT 1;\n```\nDone", "sql") == "SELECT 1"
    assert extract_code("SELECT 1", "sql") == "SELECT 1"


# --- Privacy ---

def run_cli(monkeypatch, *arguments):
    monkeypatch.setattr(sys, "argv", ["ask", *map(str, arguments)])
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    monkeypatch.setattr(llm, "check_ready", lambda: None)
    ask.main()


def test_own_files_are_not_sent_without_permission(monkeypatch, fake_ai, tmp_path):
    path = tmp_path / "private.csv"
    path.write_text("name,salary\nA,10\nB,20\n")
    with pytest.raises(SystemExit, match="Nothing was sent"):
        run_cli(monkeypatch, path, "Total salary?")
    assert fake_ai["prompts"] == []
    fake_ai["replies"] = ["SELECT sum(salary) AS total FROM data", "The total is 30."]
    run_cli(monkeypatch, path, "Total salary?", "--yes")
    assert len(fake_ai["prompts"]) == 2


def test_samples_and_local_models_need_no_permission(monkeypatch, fake_ai, tmp_path):
    fake_ai["replies"] = ["CANNOT: x", "CANNOT: x"]
    run_cli(monkeypatch, config.SAMPLES_DIR / "sales_orders.csv", "?")
    (tmp_path / "p.csv").write_text("a,b\n1,2\n3,4\n")
    run_cli(monkeypatch, tmp_path / "p.csv", "?", "--model", "llama")
    llm.use(config.DEFAULT_MODEL)
    assert len(fake_ai["prompts"]) == 2
