"""
Prints one branch, product and price record from the SQLite database to prove
the pipeline populated it. Run directly (`python tests/test_db_queries.py`) or
through pytest with `-s` to see the output. Skipped when the database file
doesn't exist yet (the pipeline hasn't been run on this machine).
"""
import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config import settings


def fetch_samples(path=settings.database.db_path):
    # Opened read-only, so this check can never create or change the database.
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        def one(sql):
            row = conn.execute(sql).fetchone()
            return dict(row) if row else None

        return {
            "branch": one("SELECT * FROM branches LIMIT 1"),
            "product": one("SELECT * FROM products LIMIT 1"),
            "price": one("SELECT * FROM prices LIMIT 1"),
            "sync": one("SELECT * FROM branch_syncs LIMIT 1"),
            "counts": {
                table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in ("branches", "products", "prices", "branch_syncs")
            },
        }
    finally:
        conn.close()


def print_samples(samples):
    for name in ("branch", "product", "price", "sync"):
        print(f"--- {name} ---")
        print(json.dumps(samples[name], ensure_ascii=False, indent=2))
    print(f"--- counts ---\n{samples['counts']}")


def test_database_has_branch_product_and_price():
    if not settings.database.db_path.exists():
        pytest.skip(f"No database at {settings.database.db_path}; run the pipeline first")

    samples = fetch_samples()

    print_samples(samples)
    assert samples["branch"] and samples["product"] and samples["price"]


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print_samples(fetch_samples())
