import logging
import os
from typing import Any, Dict, List, Optional

from motor.motor_asyncio import AsyncIOMotorClient
from pymongo import ASCENDING, UpdateOne

from src.config import settings
from src.db.models import BranchModel, PriceRecordModel, ProductModel

logger = logging.getLogger(__name__)


class DatabaseManager:
    def __init__(self, uri: Optional[str] = None, db_name: Optional[str] = None):
        # An explicit uri wins, then MONGODB_URI (from the environment or .env,
        # which src.config loads).
        self.uri = uri or os.getenv("MONGODB_URI")
        if not self.uri:
            raise RuntimeError("MONGODB_URI is not set; copy .env.example to .env")
        self.client = AsyncIOMotorClient(
            self.uri, serverSelectionTimeoutMS=settings.database.server_selection_timeout_ms
        )
        self.db = self.client[db_name or settings.database.name]
        self.branches = self.db["branches"]
        self.products = self.db["products"]
        self.prices = self.db["prices"]

    async def setup_indexes(self) -> None:
        # The branch and price keys are the upsert filters, so they are unique.
        await self.branches.create_index(
            [("chain_id", ASCENDING), ("branch_id", ASCENDING)], unique=True
        )
        await self.prices.create_index(
            [("barcode", ASCENDING), ("chain_id", ASCENDING), ("branch_id", ASCENDING)], unique=True
        )
        await self.products.create_index([("canonical_category", ASCENDING)])

    async def bulk_upsert_branches(self, branches: List[BranchModel]) -> Dict[str, int]:
        return await _bulk_write(self.branches, branch_upsert_ops(branches))

    async def bulk_upsert_products(self, products: List[ProductModel]) -> Dict[str, int]:
        return await _bulk_write(self.products, product_upsert_ops(products))

    async def bulk_upsert_prices(self, prices: List[PriceRecordModel]) -> Dict[str, int]:
        return await _bulk_write(self.prices, price_upsert_ops(prices))

    def close(self) -> None:
        self.client.close()


def branch_upsert_ops(branches: List[BranchModel]) -> List[UpdateOne]:
    return [
        UpdateOne(
            {"chain_id": b.chain_id, "branch_id": b.branch_id},
            {"$set": b.model_dump()},
            upsert=True,
        )
        for b in branches
    ]


def product_upsert_ops(products: List[ProductModel]) -> List[UpdateOne]:
    ops = []
    for p in products:
        fields = p.model_dump(exclude={"barcode", "canonical_category"})
        ops.append(UpdateOne(
            {"_id": p.barcode},
            # canonical_category is assigned later by the NLP phase, so a daily
            # re-run only sets it on new products and never resets it.
            {"$set": fields, "$setOnInsert": {"canonical_category": p.canonical_category}},
            upsert=True,
        ))
    return ops


def price_upsert_ops(prices: List[PriceRecordModel]) -> List[UpdateOne]:
    # One record per product per branch, holding the latest price.
    return [
        UpdateOne(
            {"barcode": p.barcode, "chain_id": p.chain_id, "branch_id": p.branch_id},
            {"$set": {"price": p.price, "date": p.date}},
            upsert=True,
        )
        for p in prices
    ]


async def _bulk_write(collection, ops: List[UpdateOne]) -> Dict[str, Any]:
    if not ops:
        return {"upserted": 0, "modified": 0, "matched": 0}
    result = await collection.bulk_write(ops, ordered=False)
    counts = {
        "upserted": result.upserted_count,
        "modified": result.modified_count,
        "matched": result.matched_count,
    }
    logger.info("%s: %s", collection.name, counts)
    return counts
