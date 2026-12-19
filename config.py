"""Central settings. Change values here instead of hunting through the code."""

from pathlib import Path

BASE_DIR = Path(__file__).parent

# --- Files ---
SAMPLES_DIR = BASE_DIR / "samples"    # made-up data, committed to git
DATA_DIR = BASE_DIR / "data"          # your own files, git-ignored
SUPPORTED_EXTENSIONS = {".csv", ".xlsx"}

# --- Data quality checks ---
# Cells that mean "missing" although something is typed in them (compared in lower case)
PLACEHOLDERS = {"n/a", "na", "n.a.", "-", "--", "?", "null", "none", "nan", "unknown", "missing", "tbd", "#n/a"}
KIND_THRESHOLD = 0.8          # a column is a number/date column if this share of its values reads as one
RARE = 0.05                   # negatives or percentages over 100 are suspicious only if rarer than this
EXTREME_RATIO = 10            # flag values this many times above what's typical for the same kind of row
EXTREME_MAX_SHARE = 0.01      # more than this share of "extremes" means the data is just skewed
FORMULA_SHARE = 0.9           # "revenue = units x price" counts as a rule if this share of rows follow it
# Names that no spelling rule can match. Add your own: every name in a group means the same thing.
ALIASES = [
    {"ksa", "saudi arabia", "kingdom of saudi arabia"},
    {"uae", "united arab emirates", "emirates"},
    {"uk", "united kingdom", "great britain"},
    {"usa", "us", "united states", "united states of america"},
]

# --- Analysis ---
# A pattern is reported only if it's both big enough to matter and very unlikely to be chance.
# MIN_Z = how many standard errors away from "no pattern". It's strict because hundreds of comparisons are made,
# and some would look striking by luck alone. Measured on 30 datasets with a planted shift and 60 shuffled ones:
# 3 invented 20 patterns, 3.5 invented 5, 4 invented none and missed 1 of 30, 4.5 missed 8 of 30.
MIN_Z = 4
SEASON_MIN_Z = 3              # only four quarters are compared, so luck has far fewer chances
MIN_CORRELATION = 0.3         # weaker links are ignored (0 = none, 1 = perfect)
MIN_GROUP_EFFECT = 0.1        # share of the differences that the groups must explain
MIN_SHIFT = 0.3               # a group's share of rows must change by at least 30%
OUTLIER_Z = 5                 # distance from what's typical for the same group, in robust standard deviations

REPORTS_DIR = BASE_DIR / "reports"    # generated reports, git-ignored
