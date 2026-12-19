"""Create the made-up sample data, with problems planted on purpose.

Zephyra Trading is a fictional company. The script first builds a clean sales table with known
patterns, then breaks specific rows in known ways. Every planted problem is written to
samples/answer_key.json, so later phases can be tested against the truth.

Run:  .venv/bin/python scripts/make_sample_data.py     (same output every time: the seed is fixed)
"""

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from openpyxl import Workbook

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # allow "import config" from scripts/

import config

SEED = 42
N_ORDERS = 1200

# product: (category, list price in AED, typical units per order)
PRODUCTS = {
    "Office Chair": ("Furniture", 450, 12),
    "Standing Desk": ("Furniture", 1600, 5),
    "Filing Cabinet": ("Furniture", 700, 6),
    "Laser Printer": ("Electronics", 1200, 4),
    "Monitor 27in": ("Electronics", 900, 10),
    "Paper Box": ("Supplies", 85, 60),
    "Toner Cartridge": ("Supplies", 260, 20),
}
REGIONS = {"UAE": 0.45, "KSA": 0.30, "Oman": 0.15, "Qatar": 0.10}
REPS = ["Layla Haddad", "Omar Siddiqui", "Priya Menon", "Daniel Costa", "Mei Tan"]
CUSTOMERS = [f"Customer {i:03d}" for i in range(1, 81)]

REGION_VARIANTS = {"UAE": ["U.A.E.", "uae", "United Arab Emirates"],
                   "KSA": ["Saudi Arabia", "ksa", "KSA "], "Oman": ["oman", " Oman"], "Qatar": ["QATAR"]}


def make_clean(rng: np.random.Generator) -> pd.DataFrame:
    """A clean table with patterns the analysis should find (see PATTERNS)."""
    months = pd.date_range("2024-01-01", "2025-12-01", freq="MS")
    # Orders grow steadily, with a peak every Q4
    weights = np.array([(1 + 0.025 * i) * (1.4 if m.month >= 10 else 1) for i, m in enumerate(months)])
    rows = []
    for month in rng.choice(months, N_ORDERS, p=weights / weights.sum()):
        date = pd.Timestamp(month) + pd.Timedelta(days=int(rng.integers(0, 28)))
        # Oman loses most of its orders from July 2025
        shares = {r: s * (0.3 if r == "Oman" and date >= pd.Timestamp("2025-07-01") else 1)
                  for r, s in REGIONS.items()}
        region = str(rng.choice(list(shares), p=np.array(list(shares.values())) / sum(shares.values())))
        product = str(rng.choice(list(PRODUCTS)))
        category, price, typical_units = PRODUCTS[product]
        discount = int(rng.choice([0, 5, 10, 15, 20], p=[0.4, 0.2, 0.2, 0.1, 0.1]))
        # Bigger discounts go with bigger orders
        units = max(1, round(typical_units * rng.uniform(0.6, 1.4) * (1 + discount / 25)))
        delivery = int(rng.integers(2, 8)) + (4 if region == "KSA" else 0)   # KSA delivers slower
        rating = int(np.clip(round(5.4 - 0.25 * delivery + rng.normal(0, 0.5)), 1, 5))   # slow = unhappy
        rows.append([date, region, str(rng.choice(CUSTOMERS)), str(rng.choice(REPS)), product, category,
                     units, float(price), discount, delivery, rating])
    df = pd.DataFrame(rows, columns=["order_date", "region", "customer", "sales_rep", "product", "category",
                                     "units", "unit_price", "discount_pct", "delivery_days", "rating"])
    df = df.sort_values("order_date", ignore_index=True)
    df.insert(0, "order_id", [f"ORD-{i:05d}" for i in range(1, len(df) + 1)])

    # One real but unusual order: an outlier that is NOT a mistake
    big = df.index[df["product"] == "Paper Box"][40]
    df.loc[big, "units"] = 900
    df["revenue"] = (df["units"] * df["unit_price"] * (1 - df["discount_pct"] / 100)).round(2)
    df["currency"] = "AED"
    return df


PATTERNS = [
    "Revenue grows from 2024 to 2025",
    "Order count peaks in Q4 of both years",
    "Oman's orders drop sharply from July 2025",
    "Larger discounts go with larger orders (more units)",
    "KSA deliveries take about 4 days longer",
    "Slower deliveries get lower ratings",
]


def make_messy(clean: pd.DataFrame, rng: np.random.Generator) -> tuple[pd.DataFrame, dict]:
    """Break specific rows. Each problem gets its own rows, so no row has two problems."""
    df = clean.astype(object).copy()
    df["order_date"] = clean["order_date"].dt.strftime("%Y-%m-%d")
    big_order = clean.index[clean["units"] == 900][0]
    free = [int(i) for i in rng.permutation(clean.index) if i != big_order]
    issues = {}

    def take(name: str, count: int, description: str, column: str | None) -> list[int]:
        picked = sorted(free.pop() for _ in range(count))
        issues[name] = {"description": description, "column": column, "count": count,
                        "order_ids": clean.loc[picked, "order_id"].tolist()}
        return picked

    df.loc[take("missing_customer", 36, "Blank cell", "customer"), "customer"] = None
    df.loc[take("missing_rating", 90, "Blank cell", "rating"), "rating"] = None
    for i in take("placeholder_sales_rep", 15, "Missing, but written as N/A, - or unknown", "sales_rep"):
        df.loc[i, "sales_rep"] = str(rng.choice(["N/A", "-", "unknown"]))
    for i in take("region_spelling", 70, "Same region written another way (case, spaces, full name)", "region"):
        df.loc[i, "region"] = str(rng.choice(REGION_VARIANTS[df.loc[i, "region"]]))
    for i in take("date_day_first", 40, "Date written as DD/MM/YYYY instead of YYYY-MM-DD", "order_date"):
        df.loc[i, "order_date"] = clean.loc[i, "order_date"].strftime("%d/%m/%Y")
    for i in take("date_text_month", 25, "Date written like 14 Mar 2024", "order_date"):
        df.loc[i, "order_date"] = clean.loc[i, "order_date"].strftime("%d %b %Y")
    df.loc[take("date_impossible", 2, "Date that does not exist", "order_date"), "order_date"] = "2025-02-30"
    df.loc[take("date_future", 2, "Date far in the future (typo in the year)", "order_date"), "order_date"] = "2052-06-15"
    for i in take("price_as_text", 20, "Number stored as text, e.g. 'AED 1,600.00'", "unit_price"):
        df.loc[i, "unit_price"] = f"AED {clean.loc[i, 'unit_price']:,.2f}"
    for i in take("price_typo", 3, "Price 100 times too high (missing decimal point)", "unit_price"):
        df.loc[i, "unit_price"] = clean.loc[i, "unit_price"] * 100
    for i in take("negative_units", 4, "Negative quantity", "units"):
        df.loc[i, "units"] = -clean.loc[i, "units"]
    df.loc[take("discount_over_100", 2, "Discount above 100%", "discount_pct"), "discount_pct"] = 150
    for i in take("revenue_mismatch", 8, "Revenue is not units x price x (1 - discount)", "revenue"):
        df.loc[i, "revenue"] = round(clean.loc[i, "revenue"] * 1.35, 2)

    # Duplicates are added rows, so they go last
    copies = df.loc[take("duplicate_rows", 12, "Exact copy of another row", None)]
    reused = df.loc[take("duplicate_order_id", 3, "Order ID used twice for different orders", "order_id")].copy()
    reused["units"] = [int(u) + 1 for u in reused["units"]]
    reused["revenue"] = [round(u * p * (1 - d / 100), 2) for u, p, d in
                         zip(reused["units"], reused["unit_price"], reused["discount_pct"])]
    df = pd.concat([df, copies, reused]).sort_values("order_id", kind="stable", ignore_index=True)
    return df, issues


def clean_facts(clean: pd.DataFrame) -> dict:
    """Correct totals, computed before anything was broken."""
    year = clean["order_date"].dt.year
    return {
        "orders": len(clean),
        "total_revenue": round(float(clean["revenue"].sum()), 2),
        "revenue_by_year": {str(k): round(float(v), 2) for k, v in clean.groupby(year)["revenue"].sum().items()},
        "revenue_by_region": {k: round(float(v), 2) for k, v in clean.groupby("region")["revenue"].sum().items()},
        "revenue_by_product": {k: round(float(v), 2) for k, v in clean.groupby("product")["revenue"].sum().items()},
    }


def write_targets(path: Path) -> None:
    """A small Excel file laid out for people: title rows above the header, a blank row, a total row."""
    book = Workbook()
    sheet = book.active
    sheet.title = "Targets 2025"
    sheet.append(["Zephyra Trading: revenue targets 2025"])
    sheet.append(["All figures in AED"])
    sheet.append([])
    sheet.append(["Region", "Q1", "Q2", "Q3", "Q4"])
    targets = {"UAE": [420000, 480000, 540000, 750000], "KSA": [300000, 320000, 350000, 480000],
               "Oman": [140000, 150000, 160000, 220000], "Qatar": [90000, 95000, 100000, 150000]}
    for region, values in targets.items():
        sheet.append([region, *values])
    sheet.append(["Total", *[sum(column) for column in zip(*targets.values())]])
    notes = book.create_sheet("Notes")
    notes.append(["Targets were set in December 2024 and have not been revised."])
    book.save(path)


def main() -> None:
    rng = np.random.default_rng(SEED)
    clean = make_clean(rng)
    messy, issues = make_messy(clean, rng)
    big = clean.loc[clean["units"] == 900, "order_id"].iloc[0]

    config.SAMPLES_DIR.mkdir(exist_ok=True)
    messy.to_csv(config.SAMPLES_DIR / "sales_orders.csv", index=False)
    write_targets(config.SAMPLES_DIR / "targets_2025.xlsx")
    key = {
        "rows_in_file": len(messy),
        "issues": issues,
        "genuine_outlier": {"order_id": big, "note": "900 units of Paper Box: unusual but real, do not delete"},
        "constant_columns": ["currency"],
        "patterns": PATTERNS,
        "clean_facts": clean_facts(clean),
    }
    (config.SAMPLES_DIR / "answer_key.json").write_text(json.dumps(key, indent=2) + "\n")
    print(f"{len(messy)} rows, {len(issues)} kinds of problem -> {config.SAMPLES_DIR}/")


if __name__ == "__main__":
    main()
