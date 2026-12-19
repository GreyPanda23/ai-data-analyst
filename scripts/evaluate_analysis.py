"""Score the analysis: does it find the patterns we planted, and stay quiet when there are none?

The second half matters as much as the first. Shuffling every column separately keeps realistic values
but destroys all real links, so any pattern reported there is a false discovery.

Run:  .venv/bin/python scripts/evaluate_analysis.py [--seeds 5] [--shuffled 20]
"""

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # allow imports from scripts/

from analyst.clean import clean
from analyst.eda import Finding, analyse
from analyst.loader import Table
from analyst.quality import check_quality
from scripts import make_sample_data as maker


def _related(f: Finding, a: str, b: str, sign: int) -> bool:
    return f.kind == "relationship" and set(f.facts["columns"]) == {a, b} and f.facts["correlation"] * sign > 0


# planted pattern -> how to recognise it among the findings
PATTERNS = {
    "growth 2024 to 2025": lambda f: f.kind == "growth" and f.facts["change_pct"] > 0,
    "Q4 peak": lambda f: f.kind == "season" and f.facts["quarter"] == 4 and f.facts["difference_pct"] > 0,
    "Oman drop, July 2025": lambda f: f.kind == "shift" and f.facts["group"] == "Oman"
    and "2025-05" <= f.facts["from_month"] <= "2025-09",
    "discount and order size": lambda f: _related(f, "discount_pct", "units", +1),
    "KSA delivers slower": lambda f: f.kind == "group" and f.facts["number"] == "delivery_days"
    and max(f.facts["averages"], key=f.facts["averages"].get) == "KSA",
    "slow delivery, low rating": lambda f: _related(f, "delivery_days", "rating", -1),
}
TESTED_KINDS = {"season", "shift", "relationship", "group"}   # claims that a pattern is real, not just a description


def find(df: pd.DataFrame) -> list[Finding]:
    text = df.astype(object).where(df.notna(), None)
    text = text.map(lambda v: v.strftime("%Y-%m-%d") if isinstance(v, pd.Timestamp) else None if v is None else str(v))
    return analyse(clean(check_quality(Table(text, "generated.csv")))).findings


def planted(seed: int) -> tuple[list[str], list[str]]:
    """(patterns missed, trend or relationship claims that weren't planted)"""
    rng = np.random.default_rng(seed)
    messy, _ = maker.make_messy(maker.make_clean(rng), rng)
    findings = find(messy)
    missed = [name for name, test in PATTERNS.items() if not any(test(f) for f in findings)]
    extra = [f.title for f in findings if f.kind in {"season", "shift", "relationship"}
             and not any(test(f) for test in PATTERNS.values())]
    return missed, extra


def shuffled(seed: int) -> list[str]:
    """False discoveries in data without any real pattern."""
    rng = np.random.default_rng(seed)
    df = maker.make_clean(rng)
    for column in df.columns:
        df[column] = rng.permutation(df[column].to_numpy())
    days = pd.date_range("2024-01-01", "2025-12-31")
    df["order_date"] = rng.choice(days, len(df))   # no growth and no season either
    return [f.title for f in find(df) if f.kind in TESTED_KINDS]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seeds", type=int, default=5, help="extra datasets with the planted patterns")
    parser.add_argument("--shuffled", type=int, default=20, help="datasets without any pattern")
    args = parser.parse_args()
    for seed in [maker.SEED, *range(1, args.seeds + 1)]:
        missed, extra = planted(seed)
        name = "sample data" if seed == maker.SEED else f"fresh data {seed}"
        print(f"{name:13} {len(PATTERNS) - len(missed)}/{len(PATTERNS)} patterns found"
              + (f" · missed: {', '.join(missed)}" if missed else "") + (f" · not planted: {'; '.join(extra)}" if extra else ""))
    false = [(seed, title) for seed in range(100, 100 + args.shuffled) for title in shuffled(seed)]
    print(f"\nShuffled data: {len(false)} false discoveries in {args.shuffled} datasets")
    for seed, title in false:
        print(f"    {seed}: {title}")


if __name__ == "__main__":
    main()
