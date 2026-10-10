"""
SQLite storage for branches, products and prices.

Each branch's PriceFull file is a complete snapshot of what the branch sells,
so prices are synced one branch at a time: the snapshot is diffed against the
stored rows and only the differences are written, in a single transaction.
Prices missing from the snapshot are deleted. An identical snapshot is skipped.
"""
import datetime
import hashlib
import json
import logging
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, List, Optional, Union

from src.config import settings
from src.db.models import BranchModel, PriceRecordModel, ProductModel, PromotionModel

logger = logging.getLogger(__name__)

# Bumped whenever SCHEMA changes incompatibly. The database holds only data
# derived from the chains' files, so an outdated file is rebuilt, not migrated.
SCHEMA_VERSION = 4

SCHEMA = """
CREATE TABLE IF NOT EXISTS branches (
    chain_id         TEXT NOT NULL,
    branch_id        TEXT NOT NULL,
    chain_name       TEXT NOT NULL,
    branch_name      TEXT NOT NULL,
    delivery_enabled INTEGER NOT NULL CHECK (delivery_enabled IN (0, 1)),
    PRIMARY KEY (chain_id, branch_id)
);

-- name_chain_id: the chain that owns the product's details, initially the chain
-- whose listing created it. Chains spell a shared barcode's name differently;
-- only the owner's syncs update it, so chains don't overwrite each other's
-- spelling daily. When the owner stops selling the product, ownership passes to
-- a chain that still sells it (see _hand_over_names).
CREATE TABLE IF NOT EXISTS products (
    barcode              TEXT PRIMARY KEY,
    name                 TEXT NOT NULL,
    name_chain_id        TEXT NOT NULL,
    manufacturer         TEXT NOT NULL,
    -- canonical_category and brand are assigned by the NLP phase and never
    -- touched by syncs.
    canonical_category   TEXT NOT NULL DEFAULT '',
    brand                TEXT NOT NULL DEFAULT '',
    is_private_label     INTEGER NOT NULL CHECK (is_private_label IN (0, 1)),
    is_universal_barcode INTEGER NOT NULL CHECK (is_universal_barcode IN (0, 1)),
    is_weighted          INTEGER NOT NULL CHECK (is_weighted IN (0, 1)),
    unit                 TEXT NOT NULL,
    pack_size            REAL CHECK (pack_size > 0)
);
CREATE INDEX IF NOT EXISTS idx_products_category ON products (canonical_category);
CREATE INDEX IF NOT EXISTS idx_products_brand ON products (brand);

-- date: the snapshot date on which this price took effect. Unchanged prices
-- keep their date, so a daily sync only rewrites rows whose price changed.
CREATE TABLE IF NOT EXISTS prices (
    barcode   TEXT NOT NULL REFERENCES products (barcode),
    chain_id  TEXT NOT NULL,
    branch_id TEXT NOT NULL,
    price     REAL NOT NULL CHECK (price > 0),
    date      TEXT NOT NULL,
    PRIMARY KEY (barcode, chain_id, branch_id),
    FOREIGN KEY (chain_id, branch_id) REFERENCES branches (chain_id, branch_id)
);
CREATE INDEX IF NOT EXISTS idx_prices_branch ON prices (chain_id, branch_id);

-- The last snapshot synced per branch: its fingerprint lets an identical
-- snapshot be skipped, and snapshot_date says how fresh the branch's prices are.
CREATE TABLE IF NOT EXISTS branch_syncs (
    chain_id      TEXT NOT NULL,
    branch_id     TEXT NOT NULL,
    fingerprint   TEXT NOT NULL,
    snapshot_date TEXT NOT NULL,
    synced_at     TEXT NOT NULL,
    PRIMARY KEY (chain_id, branch_id),
    FOREIGN KEY (chain_id, branch_id) REFERENCES branches (chain_id, branch_id)
);

-- A branch's current deals, normalized from its PromoFull file (see
-- PromotionModel). content_hash lets a daily sync rewrite only changed deals.
CREATE TABLE IF NOT EXISTS promotions (
    chain_id           TEXT NOT NULL,
    branch_id          TEXT NOT NULL,
    promotion_id       TEXT NOT NULL,
    description        TEXT NOT NULL,
    kind               TEXT,
    min_qty            REAL,
    discounted_price   REAL,
    discount_rate      REAL,
    paid_qty           INTEGER,
    max_uses           INTEGER,
    member_only        INTEGER NOT NULL CHECK (member_only IN (0, 1)),
    starts_at          TEXT NOT NULL,
    ends_at            TEXT NOT NULL,
    supported          INTEGER NOT NULL CHECK (supported IN (0, 1)),
    unsupported_reason TEXT NOT NULL,
    content_hash       TEXT NOT NULL,
    PRIMARY KEY (chain_id, branch_id, promotion_id),
    FOREIGN KEY (chain_id, branch_id) REFERENCES branches (chain_id, branch_id)
);

CREATE TABLE IF NOT EXISTS promotion_items (
    chain_id     TEXT NOT NULL,
    branch_id    TEXT NOT NULL,
    promotion_id TEXT NOT NULL,
    barcode      TEXT NOT NULL,
    is_gift      INTEGER NOT NULL CHECK (is_gift IN (0, 1)),
    PRIMARY KEY (chain_id, branch_id, promotion_id, barcode),
    FOREIGN KEY (chain_id, branch_id, promotion_id)
        REFERENCES promotions (chain_id, branch_id, promotion_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_promotion_items_barcode ON promotion_items (barcode, chain_id);

CREATE TABLE IF NOT EXISTS promotion_syncs (
    chain_id      TEXT NOT NULL,
    branch_id     TEXT NOT NULL,
    fingerprint   TEXT NOT NULL,
    snapshot_date TEXT NOT NULL,
    synced_at     TEXT NOT NULL,
    PRIMARY KEY (chain_id, branch_id),
    FOREIGN KEY (chain_id, branch_id) REFERENCES branches (chain_id, branch_id)
);
"""

# Per-connection scratch table holding the snapshot being synced. TEMP tables
# live outside the database file, so filling it costs no disk writes.
# The product columns a chain's listing describes (everything but barcode,
# ownership and the NLP-assigned canonical_category and brand). The snapshot table, the product update
# and the fingerprint are all built from this list.
PRODUCT_DETAILS = ["name", "manufacturer", "is_private_label", "is_universal_barcode", "is_weighted", "unit", "pack_size"]

SNAPSHOT_TABLE = f"""
CREATE TEMP TABLE IF NOT EXISTS snapshot (
    barcode TEXT PRIMARY KEY,
    {", ".join(PRODUCT_DETAILS)},
    price   REAL NOT NULL
)
"""


class SchemaVersionError(Exception):
    """The database file was created by an incompatible version of the schema."""


class SnapshotTooSmallError(Exception):
    """The snapshot would delete too much of a branch's stored prices."""


@dataclass
class SyncResult:
    skipped: bool = False
    inserted: int = 0
    updated: int = 0
    deleted: int = 0
    unchanged: int = 0
    products_written: int = 0
    names_handed_over: int = 0


@dataclass
class PromotionSyncResult:
    skipped: bool = False
    inserted: int = 0
    updated: int = 0
    deleted: int = 0
    unchanged: int = 0


class DatabaseManager:
    def __init__(self, path: Optional[Union[str, Path]] = None, min_snapshot_ratio: Optional[float] = None):
        self.path = Path(path) if path else settings.database.db_path
        self.min_snapshot_ratio = (
            settings.database.min_snapshot_ratio if min_snapshot_ratio is None else min_snapshot_ratio
        )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # isolation_level=None: transactions are opened explicitly in _transaction().
        self.conn = sqlite3.connect(self.path, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA temp_store = MEMORY")
        self._ensure_schema()
        # Recreated per connection, so its columns always match PRODUCT_DETAILS.
        self.conn.execute("DROP TABLE IF EXISTS temp.snapshot")
        self.conn.execute(SNAPSHOT_TABLE)

    def _ensure_schema(self) -> None:
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        is_empty = not self.conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
        if is_empty:
            self.conn.executescript(SCHEMA)
            self.conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        elif version != SCHEMA_VERSION:
            self.conn.close()
            raise SchemaVersionError(
                f"{self.path} has schema version {version}, expected {SCHEMA_VERSION}. "
                "It only holds data derived from the chains' files: delete it and re-run the pipeline."
            )

    def __enter__(self) -> "DatabaseManager":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        self.conn.close()

    # --- Reads -----------------------------------------------------------------

    def find_products(
        self, category: Optional[str] = None, barcodes: Optional[List[str]] = None
    ) -> List[sqlite3.Row]:
        """Products in `category`, or with one of `barcodes`."""
        if barcodes is not None:
            return self.conn.execute(
                f"SELECT * FROM products WHERE barcode IN ({_placeholders(barcodes)})", barcodes
            ).fetchall()
        return self.conn.execute("SELECT * FROM products WHERE canonical_category = ?", (category,)).fetchall()

    def listings(self, barcodes: List[str]) -> List[sqlite3.Row]:
        """Current prices of `barcodes` at every branch, with the products' details."""
        if not barcodes:
            return []
        return self.conn.execute(
            f"""
            SELECT pr.chain_id, pr.branch_id, pr.price, p.*
            FROM prices pr JOIN products p USING (barcode)
            WHERE pr.barcode IN ({_placeholders(barcodes)})
            """,
            barcodes,
        ).fetchall()

    def promotions_for(self, barcodes: List[str]) -> List[sqlite3.Row]:
        """
        The supported deals `barcodes` are part of, at every branch, one row per
        (deal, barcode). Gift items (the free product of a deal) are left out.
        """
        if not barcodes:
            return []
        return self.conn.execute(
            f"""
            SELECT i.barcode, pr.*
            FROM promotion_items i JOIN promotions pr USING (chain_id, branch_id, promotion_id)
            WHERE pr.supported = 1 AND i.is_gift = 0 AND i.barcode IN ({_placeholders(barcodes)})
            ORDER BY pr.promotion_id
            """,
            barcodes,
        ).fetchall()

    def synced_branches(self) -> List[sqlite3.Row]:
        """Every branch with synced prices, with the date of its latest snapshot."""
        return self.conn.execute(
            """
            SELECT b.chain_id, b.chain_name, b.branch_id, b.branch_name, s.snapshot_date
            FROM branches b JOIN branch_syncs s USING (chain_id, branch_id)
            ORDER BY b.chain_name
            """
        ).fetchall()

    # --- Writes ----------------------------------------------------------------

    def upsert_branches(self, branches: List[BranchModel]) -> None:
        with self._transaction():
            for branch in branches:
                self._upsert_branch(branch)

    def sync_branch(
        self,
        branch: BranchModel,
        products: List[ProductModel],
        prices: List[PriceRecordModel],
        snapshot_date: str,
    ) -> SyncResult:
        """
        Makes the stored prices of `branch` match the snapshot `prices`, writing
        only what changed. `products` must cover every barcode in `prices`.
        Raises SnapshotTooSmallError, without writing, when the snapshot is much
        smaller than what is stored.
        """
        key = (branch.chain_id, branch.branch_id)
        foreign = [p for p in prices if (p.chain_id, p.branch_id) != key]
        if foreign:
            raise ValueError(f"{len(foreign)} price records are not for branch {key}")
        missing = {p.barcode for p in prices} - {p.barcode for p in products}
        if missing:
            raise ValueError(f"{len(missing)} price records have no product, e.g. {sorted(missing)[:3]}")
        # A file may list a barcode twice; the last listing wins.
        prices = list({p.barcode: p for p in prices}.values())
        fingerprint = snapshot_fingerprint(products, prices)

        with self._transaction():
            self._upsert_branch(branch)

            stored = self.conn.execute(
                "SELECT fingerprint FROM branch_syncs WHERE chain_id = ? AND branch_id = ?", key
            ).fetchone()
            if stored and stored["fingerprint"] == fingerprint:
                self._record_sync(branch, fingerprint, snapshot_date)
                return SyncResult(skipped=True, unchanged=len(prices))

            stored_count = self.conn.execute(
                "SELECT COUNT(*) FROM prices WHERE chain_id = ? AND branch_id = ?", key
            ).fetchone()[0]
            if stored_count and len(prices) < self.min_snapshot_ratio * stored_count:
                raise SnapshotTooSmallError(
                    f"{branch.branch_name}: snapshot has {len(prices)} prices, "
                    f"{stored_count} stored (min ratio {self.min_snapshot_ratio})"
                )

            self._load_snapshot(products, prices)
            result = SyncResult()
            result.products_written = self._sync_products(branch.chain_id)
            result.deleted = self.conn.execute(
                "DELETE FROM prices WHERE chain_id = ? AND branch_id = ? "
                "AND barcode NOT IN (SELECT barcode FROM snapshot)",
                key,
            ).rowcount
            result.inserted, result.updated = self._sync_prices(key, snapshot_date)
            result.unchanged = len(prices) - result.inserted - result.updated
            if result.deleted:
                result.names_handed_over = self._hand_over_names(branch.chain_id)
            self._record_sync(branch, fingerprint, snapshot_date)
            return result

    def sync_branch_promotions(
        self, branch: BranchModel, promotions: List[PromotionModel], snapshot_date: str
    ) -> PromotionSyncResult:
        """
        Makes the stored deals of `branch` match the snapshot `promotions`: new
        and changed deals are written, deals missing from the snapshot (ended)
        are deleted with their items, unchanged deals aren't touched. An
        identical snapshot is skipped. An empty snapshot is refused while deals
        are stored, since a chain publishing no deals at all means a broken file.
        """
        key = (branch.chain_id, branch.branch_id)
        foreign = [p for p in promotions if (p.chain_id, p.branch_id) != key]
        if foreign:
            raise ValueError(f"{len(foreign)} promotions are not for branch {key}")
        snapshot = {p.promotion_id: (p, _promotion_hash(p)) for p in promotions}
        fingerprint = hashlib.sha256("\n".join(sorted(h for _, h in snapshot.values())).encode()).hexdigest()

        with self._transaction():
            self._upsert_branch(branch)
            stored_sync = self.conn.execute(
                "SELECT fingerprint FROM promotion_syncs WHERE chain_id = ? AND branch_id = ?", key
            ).fetchone()
            if stored_sync and stored_sync["fingerprint"] == fingerprint:
                self._record_promotion_sync(branch, fingerprint, snapshot_date)
                return PromotionSyncResult(skipped=True, unchanged=len(snapshot))

            stored = {row[0]: row[1] for row in self.conn.execute(
                "SELECT promotion_id, content_hash FROM promotions WHERE chain_id = ? AND branch_id = ?", key
            )}
            if stored and not snapshot:
                raise SnapshotTooSmallError(f"{branch.branch_name}: promotions snapshot is empty, {len(stored)} stored")

            result = PromotionSyncResult()
            stale = [pid for pid, h in stored.items() if pid not in snapshot or snapshot[pid][1] != h]
            self.conn.executemany(
                "DELETE FROM promotions WHERE chain_id = ? AND branch_id = ? AND promotion_id = ?",
                [(*key, pid) for pid in stale],
            )
            for pid, (promotion, content_hash) in snapshot.items():
                if stored.get(pid) == content_hash:
                    result.unchanged += 1
                    continue
                if pid in stored:
                    result.updated += 1
                else:
                    result.inserted += 1
                self._insert_promotion(promotion, content_hash)
            result.deleted = sum(1 for pid in stale if pid not in snapshot)
            self._record_promotion_sync(branch, fingerprint, snapshot_date)
            return result

    def _insert_promotion(self, p: PromotionModel, content_hash: str) -> None:
        fields = p.model_dump(exclude={"items"})
        fields.update(member_only=int(p.member_only), supported=int(p.supported), content_hash=content_hash)
        self.conn.execute(
            f"INSERT INTO promotions ({', '.join(fields)}) VALUES ({', '.join(':' + c for c in fields)})", fields
        )
        self.conn.executemany(
            "INSERT OR REPLACE INTO promotion_items VALUES (?, ?, ?, ?, ?)",
            [(p.chain_id, p.branch_id, p.promotion_id, i.barcode, int(i.is_gift)) for i in p.items],
        )

    def _record_promotion_sync(self, branch: BranchModel, fingerprint: str, snapshot_date: str) -> None:
        self.conn.execute(
            """
            INSERT INTO promotion_syncs (chain_id, branch_id, fingerprint, snapshot_date, synced_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (chain_id, branch_id) DO UPDATE SET
                fingerprint = excluded.fingerprint,
                snapshot_date = excluded.snapshot_date,
                synced_at = excluded.synced_at
            """,
            (branch.chain_id, branch.branch_id, fingerprint, snapshot_date,
             datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")),
        )

    def _upsert_branch(self, branch: BranchModel) -> None:
        self.conn.execute(
            """
            INSERT INTO branches (chain_id, branch_id, chain_name, branch_name, delivery_enabled)
            VALUES (:chain_id, :branch_id, :chain_name, :branch_name, :delivery_enabled)
            ON CONFLICT (chain_id, branch_id) DO UPDATE SET
                chain_name = excluded.chain_name,
                branch_name = excluded.branch_name,
                delivery_enabled = excluded.delivery_enabled
            """,
            branch.model_dump(),
        )

    def _load_snapshot(self, products: List[ProductModel], prices: List[PriceRecordModel]) -> None:
        by_barcode = {p.barcode: p for p in products}
        self.conn.execute("DELETE FROM temp.snapshot")
        placeholders = ", ".join("?" * (len(PRODUCT_DETAILS) + 2))
        self.conn.executemany(
            f"INSERT OR REPLACE INTO temp.snapshot VALUES ({placeholders})",
            [(p.barcode, *_product_details(by_barcode[p.barcode]), p.price) for p in prices],
        )

    def _sync_products(self, chain_id: str) -> int:
        # New products are owned by this chain. Existing ones are updated only by
        # their owning chain, and only when something changed. canonical_category
        # is never updated, so categories assigned later (by the NLP phase) survive.
        columns = ", ".join(PRODUCT_DETAILS)
        updates = ", ".join(f"{c} = excluded.{c}" for c in PRODUCT_DETAILS)
        changed = " OR ".join(f"products.{c} IS NOT excluded.{c}" for c in PRODUCT_DETAILS)
        return self.conn.execute(
            f"""
            INSERT INTO products (barcode, name_chain_id, {columns})
            SELECT barcode, ?, {columns} FROM temp.snapshot WHERE true
            ON CONFLICT (barcode) DO UPDATE SET {updates}
            WHERE products.name_chain_id = excluded.name_chain_id AND ({changed})
            """,
            (chain_id,),
        ).rowcount

    def _sync_prices(self, key: tuple, snapshot_date: str) -> tuple:
        inserted = self.conn.execute(
            """
            SELECT COUNT(*) FROM temp.snapshot s
            WHERE NOT EXISTS (
                SELECT 1 FROM prices p
                WHERE p.barcode = s.barcode AND p.chain_id = ? AND p.branch_id = ?
            )
            """,
            key,
        ).fetchone()[0]
        written = self.conn.execute(
            """
            INSERT INTO prices (barcode, chain_id, branch_id, price, date)
            SELECT barcode, ?, ?, price, ? FROM temp.snapshot WHERE true
            ON CONFLICT (barcode, chain_id, branch_id) DO UPDATE SET
                price = excluded.price,
                date = excluded.date
            WHERE prices.price != excluded.price
            """,
            (*key, snapshot_date),
        ).rowcount
        return inserted, written - inserted

    def _hand_over_names(self, chain_id: str) -> int:
        """
        Products owned by `chain_id` that it no longer sells (at any branch) but
        another chain does are handed to that chain, so a name always comes from
        a chain that sells the product. Products nobody sells keep their owner.
        """
        new_owners = self.conn.execute(
            """
            UPDATE products
            SET name_chain_id = (SELECT MIN(p.chain_id) FROM prices p WHERE p.barcode = products.barcode)
            WHERE name_chain_id = :chain
              AND NOT EXISTS (SELECT 1 FROM prices p WHERE p.barcode = products.barcode AND p.chain_id = :chain)
              AND EXISTS (SELECT 1 FROM prices p WHERE p.barcode = products.barcode)
            RETURNING name_chain_id
            """,
            {"chain": chain_id},
        ).fetchall()
        # The new owner's next snapshot may be identical to its last one; clearing
        # its fingerprint stops that sync from being skipped, so the name updates
        # to the new owner's spelling on its next run.
        for chain in {row[0] for row in new_owners}:
            self.conn.execute("UPDATE branch_syncs SET fingerprint = '' WHERE chain_id = ?", (chain,))
        return len(new_owners)

    def _record_sync(self, branch: BranchModel, fingerprint: str, snapshot_date: str) -> None:
        self.conn.execute(
            """
            INSERT INTO branch_syncs (chain_id, branch_id, fingerprint, snapshot_date, synced_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (chain_id, branch_id) DO UPDATE SET
                fingerprint = excluded.fingerprint,
                snapshot_date = excluded.snapshot_date,
                synced_at = excluded.synced_at
            """,
            (
                branch.chain_id,
                branch.branch_id,
                fingerprint,
                snapshot_date,
                datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            ),
        )

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        # IMMEDIATE takes the write lock up front, so a concurrent run waits
        # instead of failing halfway through a sync.
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        self.conn.execute("COMMIT")


def snapshot_fingerprint(products: List[ProductModel], prices: List[PriceRecordModel]) -> str:
    """Hash of the snapshot's content, independent of row order."""
    by_barcode = {p.barcode: p for p in products}
    lines = sorted(
        "\t".join([p.barcode, f"{p.price:.2f}", *map(str, _product_details(by_barcode[p.barcode]))])
        for p in prices
    )
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def _product_details(product: ProductModel) -> tuple:
    """The product's PRODUCT_DETAILS values, as stored (booleans as 0/1)."""
    values = []
    for column in PRODUCT_DETAILS:
        value = getattr(product, column)
        values.append(int(value) if isinstance(value, bool) else value)
    return tuple(values)


def _placeholders(values: list) -> str:
    return ", ".join("?" * len(values))


def _promotion_hash(promotion: PromotionModel) -> str:
    """Hash of a deal's content, items included (in a stable order)."""
    content = promotion.model_dump()
    content["items"] = sorted((i["barcode"], i["is_gift"]) for i in content["items"])
    return hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
