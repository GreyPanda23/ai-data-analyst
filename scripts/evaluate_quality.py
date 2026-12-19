"""Score the quality check against problems we planted ourselves.

For each kind of problem: how many planted rows were found, how many missed, and how many
other rows were flagged by mistake. The same checks also run on datasets made with other random
seeds, and on clean data (where they should stay quiet), so the score isn't just for one file.

Run:  .venv/bin/python scripts/evaluate_quality.py [--seeds 5]
"""

import argparse
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # allow imports from scripts/

from analyst.loader import load_table
from analyst.quality import check_quality
from scripts import make_sample_data as maker

# planted problem -> (check, column) that should report it
EXPECTED = {
    "missing_customer": ("missing", "customer"),
    "missing_rating": ("missing", "rating"),
    "placeholder_sales_rep": ("placeholder", "sales_rep"),
    "region_spelling": ("spelling", "region"),
    "date_day_first": ("date_format", "order_date"),
    "date_text_month": ("date_format", "order_date"),
    "date_impossible": ("impossible_date", "order_date"),
    "date_future": ("future_date", "order_date"),
    "price_as_text": ("number_as_text", "unit_price"),
    "price_typo": ("decimal_slip", "unit_price"),
    "negative_units": ("negative", "units"),
    "discount_over_100": ("over_100_percent", "discount_pct"),
    "revenue_mismatch": ("formula", "revenue"),
    "duplicate_rows": ("duplicate_rows", None),
    "duplicate_order_id": ("repeated_id", "order_id"),
}


def evaluate(seed: int, folder: Path) -> tuple[dict, list[str], list[str]]:
    """Returns {problem: (planted, found)}, false alarms in the messy file, and alarms in the clean one."""
    rng = np.random.default_rng(seed)
    clean = maker.make_clean(rng)
    messy, planted = maker.make_messy(clean, rng)

    def check(df, name):
        df.to_csv(folder / name, index=False)
        table = load_table(folder / name)
        return table, [i for i in check_quality(table).issues if i.severity != "info"]

    table, issues = check(messy, "messy.csv")
    flagged: dict[tuple, list[str]] = {}
    for issue in issues:
        flagged.setdefault((issue.check, issue.column), []).extend(table.df.loc[issue.rows, "order_id"])

    scores, explained = {}, {}
    for name, where in EXPECTED.items():
        truth = set(planted[name]["order_ids"])
        scores[name] = (len(truth), len(truth & set(flagged.get(where, []))))
        explained.setdefault(where, set()).update(truth)
    real_outlier = clean.loc[clean["units"] == 900, "order_id"].iloc[0]
    for column in ("units", "revenue"):   # flagged softly as "extreme", which is what we want
        explained.setdefault(("extreme", column), set()).add(real_outlier)
    false = [f"{check}/{column}: {i}" for (check, column), ids in flagged.items()
             for i in ids if i not in explained.get((check, column), set())]

    _, quiet = check(clean, "clean.csv")
    return scores, false, [f"{i.check}/{i.column}: {i.count} row(s)" for i in quiet if i.check != "extreme"]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seeds", type=int, default=5, help="how many extra datasets to generate")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        for seed in [maker.SEED, *range(1, args.seeds + 1)]:
            scores, false, quiet = evaluate(seed, Path(folder))
            planted, found = (sum(s[n] for s in scores.values()) for n in (0, 1))
            kinds = sum(p == f for p, f in scores.values())
            name = "samples/ file" if seed == maker.SEED else f"fresh data {seed}"
            print(f"{name:14} {kinds}/{len(scores)} kinds fully found · {found}/{planted} rows · "
                  f"{len(false)} false alarm(s) · {len(quiet)} on clean data")
            for problem, (p, f) in scores.items():
                if f < p:
                    print(f"    missed: {problem} ({f} of {p} found)")
            for line in false + quiet:
                print(f"    false alarm: {line}")


if __name__ == "__main__":
    main()
