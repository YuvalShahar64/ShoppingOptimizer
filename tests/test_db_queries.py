"""
Prints one branch, product and price record from MongoDB to prove the pipeline
populated it. Run directly (`python tests/test_db_queries.py`) or through
pytest with `-s` to see the output. Skipped when no MongoDB is reachable.
"""
import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.db.mongo import DatabaseManager


async def fetch_samples():
    db = DatabaseManager()
    try:
        await db.client.admin.command("ping")
        return {
            "branch": await db.branches.find_one({}, {"_id": 0}),
            "product": await db.products.find_one({}),
            "price": await db.prices.find_one({}, {"_id": 0}),
            "counts": {
                "branches": await db.branches.count_documents({}),
                "products": await db.products.count_documents({}),
                "prices": await db.prices.count_documents({}),
            },
        }
    finally:
        db.close()


def print_samples(samples):
    for name in ("branch", "product", "price"):
        print(f"--- {name} ---")
        print(json.dumps(samples[name], ensure_ascii=False, indent=2))
    print(f"--- counts ---\n{samples['counts']}")


def test_database_has_branch_product_and_price():
    try:
        samples = asyncio.run(fetch_samples())
    except Exception as error:  # no server: skip rather than fail the suite
        pytest.skip(f"MongoDB not reachable: {error.__class__.__name__}")

    print_samples(samples)
    assert samples["branch"] and samples["product"] and samples["price"]


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print_samples(asyncio.run(fetch_samples()))
