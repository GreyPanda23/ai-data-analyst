"""Small tables from other fields than the sample data, so the checks aren't tuned to one file."""

import numpy as np
import pandas as pd
import pytest

from analyst.loader import Table
from analyst.quality import check_quality
from scripts.evaluate_quality import evaluate

TODAY = pd.Timestamp("2026-01-01")


def issues(typed=False, **columns):
    df = pd.DataFrame({k: pd.Series(v, dtype=object) for k, v in columns.items()})
    df = df.where(df.notna(), None)
    report = check_quality(Table(df, "t.csv", typed=typed), today=TODAY)
    return {(i.check, i.column): i for i in report.issues}, report


@pytest.mark.parametrize("seed", [42, 7, 8])
def test_finds_every_planted_problem_and_nothing_else(tmp_path, seed):
    scores, false_alarms, on_clean_data = evaluate(seed, tmp_path)
    assert {name: s for name, s in scores.items() if s[0] != s[1]} == {}
    assert false_alarms == [] and on_clean_data == []


def test_the_input_is_never_changed():
    df = pd.DataFrame({"a": ["1", "N/A", " x"]}, dtype=object)
    before = df.copy()
    check_quality(Table(df, "t.csv"))
    pd.testing.assert_frame_equal(df, before)


def test_spellings_join_but_different_values_do_not():
    found, _ = issues(dept=["Human Resources"] * 5 + ["human  resources", "IT", "I.T.", "Version 1.5", "Version 15"])
    assert found["spelling", "dept"].rows == [5, 7]


def test_possible_typos_are_only_a_low_severity_guess():
    found, _ = issues(city=["Amsterdam"] * 20 + ["Amsterdm", "Rotterdam"])
    assert found["possible_typo", "city"].rows == [20]
    assert found["possible_typo", "city"].severity == "low"


def test_numbered_names_are_not_typos():
    found, _ = issues(room=["Room one 101"] * 20 + ["Room one 102"])
    assert found == {}


def test_repeats_matter_for_a_key_but_not_for_a_reference():
    n = 40
    found, _ = issues(employee_id=[f"E{i}" for i in range(n - 1)] + ["E0"], manager_id=["M1", "M2"] * (n // 2))
    assert found["repeated_id", "employee_id"].rows == [n - 1]
    assert ("repeated_id", "manager_id") not in found


def test_refunds_are_fine_when_common():
    found, _ = issues(balance=[str(v) for v in [10, -20, 30, -40, 50, -60]])
    assert found == {}


def test_day_month_order_without_evidence_is_flagged():
    found, _ = issues(hired=["03/04/2025", "05/06/2025", "01/02/2025"])
    assert found["ambiguous_date", "hired"].count == 3


def test_skewed_data_is_not_called_extreme():
    incomes = np.random.default_rng(0).lognormal(8, 2, 500)
    found, _ = issues(income=[str(round(v, 2)) for v in incomes])
    assert ("extreme", "income") not in found


def test_discovers_a_sum_rule():
    rng = np.random.default_rng(1)
    net, tax = rng.integers(100, 900, 60), rng.integers(1, 90, 60)
    gross = net + tax
    gross[5] += 30
    found, _ = issues(net=net.tolist(), tax=tax.tolist(), gross=gross.tolist(), typed=True)
    broken = [i for (check, _), i in found.items() if check == "formula"]
    assert broken and all(i.rows == [5] for i in broken)


def test_numbers_stored_as_text_in_excel():
    found, _ = issues(hours=[8, 7.5, "8", 6, 8, 7], typed=True)
    assert found["number_as_text", "hours"].rows == [2]


def test_identical_rows_are_only_errors_when_there_is_an_id():
    found, _ = issues(order_id=["1", "2", "3", "4", "5", "5"], item=list("abcdee"))
    assert found["duplicate_rows", None].severity == "high"
    found, _ = issues(answer=["yes", "no", "yes"], age=["30", "40", "30"])
    assert found["duplicate_rows", None].severity == "low"


def test_empty_column_and_tiny_tables():
    found, report = issues(a=["x"], b=[None])
    assert found["missing", "b"].severity == "high"
    assert report.score == 0


def test_ratings_above_their_scale():
    ratings = [str(v) for v in [1, 2, 3, 4, 5] * 8] + ["9", "4.5"]
    found, _ = issues(rating=ratings)
    assert found[("off_scale", "rating")].rows == [40] and "1 to 5 scale" in found[("off_scale", "rating")].message
    ten = [str(v) for v in range(1, 11)] * 4 + ["12"]
    found, _ = issues(score=ten)
    assert found[("off_scale", "score")].rows == [40] and "to 10 scale" in found[("off_scale", "score")].message


@pytest.mark.parametrize("name, values", [
    ("score", [str(v) for v in range(0, 101, 3)]),          # a 0-100 test score: no 5- or 10-point scale
    ("rating", [str(v) for v in [1, 2, 3] * 10]),            # only 1 to 3 used, so no scale can be inferred
    ("units", [str(v) for v in [1, 2, 3, 4, 5] * 8] + ["9"]),   # not a rating
    ("rating", [str(v) for v in [1, 2, 3, 4, 5] * 3] + ["9"]),  # too few values to be sure
])
def test_no_scale_alarm_without_a_clear_scale(name, values):
    found, _ = issues(**{name: values})
    assert ("off_scale", name) not in found
