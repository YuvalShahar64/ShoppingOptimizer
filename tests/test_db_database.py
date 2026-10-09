import sqlite3

import pytest

from src.db.database import (
    SCHEMA_VERSION,
    DatabaseManager,
    SchemaVersionError,
    SnapshotTooSmallError,
    snapshot_fingerprint,
)
from src.db.models import BranchModel, PriceRecordModel, ProductModel

RAMI = BranchModel(chain_id="7290058140886", chain_name="רמי לוי", branch_id="039",
                   branch_name="מרלוג אינטרנט", delivery_enabled=True)
SHUFERSAL = BranchModel(chain_id="7290027600007", chain_name="שופרסל", branch_id="413",
                        branch_name="שופרסל ONLINE", delivery_enabled=True)


@pytest.fixture
def db(tmp_path):
    with DatabaseManager(tmp_path / "test.db", min_snapshot_ratio=0.5) as manager:
        yield manager


def snapshot(branch, items, date="2026-10-01"):
    """items: {barcode: price} or {barcode: (price, name)}."""
    products, prices = [], []
    for barcode, value in items.items():
        price, name = value if isinstance(value, tuple) else (value, f"item {barcode}")
        products.append(ProductModel(barcode=barcode, name=name, manufacturer="יצרן", is_private_label=False,
                                     is_universal_barcode=not barcode.startswith("rami_levy_"),
                                     is_weighted=False, unit="unit", pack_size=1.0))
        prices.append(PriceRecordModel(barcode=barcode, chain_id=branch.chain_id,
                                       branch_id=branch.branch_id, price=price, date=date))
    return products, prices


def stored_prices(db, branch):
    rows = db.conn.execute(
        "SELECT barcode, price, date FROM prices WHERE chain_id = ? AND branch_id = ? ORDER BY barcode",
        (branch.chain_id, branch.branch_id),
    )
    return {r["barcode"]: (r["price"], r["date"]) for r in rows}


def sync(db, branch, items, date="2026-10-01"):
    products, prices = snapshot(branch, items, date)
    return db.sync_branch(branch, products, prices, date)


def test_schema_is_created_with_all_tables(db):
    tables = {r[0] for r in db.conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}

    assert {"branches", "products", "prices", "branch_syncs"} <= tables


def test_first_sync_inserts_branch_products_and_prices(db):
    result = sync(db, RAMI, {"7290000000017": 10.0, "7290000000024": 5.5})

    assert (result.inserted, result.updated, result.deleted, result.skipped) == (2, 0, 0, False)
    assert result.products_written == 2
    assert stored_prices(db, RAMI) == {
        "7290000000017": (10.0, "2026-10-01"),
        "7290000000024": (5.5, "2026-10-01"),
    }
    branch = db.conn.execute("SELECT * FROM branches").fetchone()
    assert (branch["branch_id"], branch["delivery_enabled"]) == ("039", 1)


def test_identical_snapshot_is_skipped_but_freshness_is_recorded(db):
    sync(db, RAMI, {"7290000000017": 10.0}, date="2026-10-01")

    result = sync(db, RAMI, {"7290000000017": 10.0}, date="2026-10-02")

    assert result.skipped and result.unchanged == 1
    # The price row keeps the date its price took effect...
    assert stored_prices(db, RAMI) == {"7290000000017": (10.0, "2026-10-01")}
    # ...while the branch records the latest snapshot it was confirmed by.
    sync_row = db.conn.execute("SELECT snapshot_date FROM branch_syncs").fetchone()
    assert sync_row["snapshot_date"] == "2026-10-02"


def test_only_changed_prices_are_rewritten(db):
    sync(db, RAMI, {"7290000000017": 10.0, "7290000000024": 5.5}, date="2026-10-01")

    result = sync(db, RAMI, {"7290000000017": 9.9, "7290000000024": 5.5}, date="2026-10-02")

    assert (result.inserted, result.updated, result.deleted, result.unchanged) == (0, 1, 0, 1)
    assert stored_prices(db, RAMI) == {
        "7290000000017": (9.9, "2026-10-02"),
        "7290000000024": (5.5, "2026-10-01"),
    }


def test_items_missing_from_snapshot_are_deleted_and_new_ones_inserted(db):
    sync(db, RAMI, {"7290000000017": 10.0, "7290000000024": 5.5, "7290000000031": 3.0})

    result = sync(db, RAMI, {"7290000000017": 10.0, "7290000000024": 5.5, "7290000000048": 7.0},
                  date="2026-10-02")

    assert (result.inserted, result.updated, result.deleted, result.unchanged) == (1, 0, 1, 2)
    assert set(stored_prices(db, RAMI)) == {"7290000000017", "7290000000024", "7290000000048"}


def test_sync_only_touches_its_own_branch(db):
    sync(db, RAMI, {"7290000000017": 10.0, "7290000000024": 5.5})
    sync(db, SHUFERSAL, {"7290000000017": 11.0})

    sync(db, RAMI, {"7290000000024": 5.5}, date="2026-10-02")

    assert stored_prices(db, SHUFERSAL) == {"7290000000017": (11.0, "2026-10-01")}


def test_product_name_change_is_synced_without_a_price_change(db):
    sync(db, RAMI, {"7290000000017": (10.0, "old name")})

    result = sync(db, RAMI, {"7290000000017": (10.0, "new name")}, date="2026-10-02")

    assert not result.skipped
    assert (result.products_written, result.updated) == (1, 0)
    assert db.conn.execute("SELECT name FROM products").fetchone()["name"] == "new name"


def test_canonical_category_survives_resync(db):
    sync(db, RAMI, {"rami_levy_100": (4.9, "עגבניה")})
    db.conn.execute("UPDATE products SET canonical_category = 'tomato'")

    sync(db, RAMI, {"rami_levy_100": (5.2, "עגבניה טרייה")}, date="2026-10-02")

    row = db.conn.execute("SELECT name, canonical_category FROM products").fetchone()
    assert (row["name"], row["canonical_category"]) == ("עגבניה טרייה", "tomato")


def test_too_small_snapshot_is_refused_and_nothing_changes(db):
    items = {f"72900000000{i:02d}": 1.0 + i for i in range(10)}
    sync(db, RAMI, items)

    with pytest.raises(SnapshotTooSmallError):
        sync(db, RAMI, {"7290000000000": 1.0}, date="2026-10-02")

    assert len(stored_prices(db, RAMI)) == 10


def test_price_without_a_product_is_rejected_before_writing(db):
    sync(db, RAMI, {"7290000000017": 10.0, "7290000000024": 5.5})
    _, prices = snapshot(RAMI, {"7290000000017": 9.0})
    products, _ = snapshot(RAMI, {"7290000000099": 1.0})

    with pytest.raises(ValueError):
        db.sync_branch(RAMI, products, prices, "2026-10-02")

    assert stored_prices(db, RAMI) == {
        "7290000000017": (10.0, "2026-10-01"),
        "7290000000024": (5.5, "2026-10-01"),
    }


def test_foreign_keys_are_enforced(db):
    with pytest.raises(sqlite3.IntegrityError):
        db.conn.execute(
            "INSERT INTO prices VALUES ('7290000000017', '7290058140886', '039', 1.0, '2026-10-01')"
        )


def test_rollback_after_partial_writes(db, monkeypatch):
    sync(db, RAMI, {"7290000000017": 10.0, "7290000000024": 5.5})

    def fail(*args):
        raise RuntimeError("crash after products and deletes were written")
    monkeypatch.setattr(db, "_sync_prices", fail)

    with pytest.raises(RuntimeError):
        sync(db, RAMI, {"7290000000017": (10.0, "renamed")}, date="2026-10-02")

    assert stored_prices(db, RAMI) == {
        "7290000000017": (10.0, "2026-10-01"),
        "7290000000024": (5.5, "2026-10-01"),
    }
    assert db.conn.execute("SELECT COUNT(*) FROM products WHERE name = 'renamed'").fetchone()[0] == 0


def test_duplicate_barcodes_in_snapshot_count_once(db):
    products, prices = snapshot(RAMI, {"7290000000017": 10.0})
    prices = prices + [prices[0].model_copy(update={"price": 11.0})]

    result = db.sync_branch(RAMI, products, prices, "2026-10-01")

    assert (result.inserted, result.unchanged) == (1, 0)
    assert stored_prices(db, RAMI) == {"7290000000017": (11.0, "2026-10-01")}


def test_prices_for_another_branch_are_rejected(db):
    products, prices = snapshot(SHUFERSAL, {"7290000000017": 10.0})

    with pytest.raises(ValueError):
        db.sync_branch(RAMI, products, prices, "2026-10-01")


def test_fingerprint_ignores_row_order_but_not_content():
    products, prices = snapshot(RAMI, {"7290000000017": 10.0, "7290000000024": 5.5})

    assert snapshot_fingerprint(products, prices) == snapshot_fingerprint(products[::-1], prices[::-1])
    changed = [prices[0].model_copy(update={"price": 10.1}), prices[1]]
    assert snapshot_fingerprint(products, prices) != snapshot_fingerprint(products, changed)


def test_database_file_is_created_with_parent_folders(tmp_path):
    path = tmp_path / "nested" / "dir" / "shopping.db"

    DatabaseManager(path).close()

    assert path.exists()


def test_first_chain_owns_a_shared_products_name(db):
    sync(db, RAMI, {"7290004131074": (6.0, "חלב 3% תנובה 1ל")})

    result = sync(db, SHUFERSAL, {"7290004131074": (6.2, "חלב תנובה 3% 1 ליטר")})

    # Shufersal's listing adds its price but doesn't rewrite Rami Levy's name.
    assert (result.inserted, result.products_written) == (1, 0)
    row = db.conn.execute("SELECT name, name_chain_id FROM products").fetchone()
    assert (row["name"], row["name_chain_id"]) == ("חלב 3% תנובה 1ל", RAMI.chain_id)


def test_only_the_owning_chain_renames_a_shared_product(db):
    sync(db, RAMI, {"7290004131074": (6.0, "rami old")})
    sync(db, SHUFERSAL, {"7290004131074": (6.2, "shufersal")})

    sync(db, SHUFERSAL, {"7290004131074": (6.3, "shufersal renamed")}, date="2026-10-02")
    assert db.conn.execute("SELECT name FROM products").fetchone()["name"] == "rami old"

    sync(db, RAMI, {"7290004131074": (6.0, "rami renamed")}, date="2026-10-02")
    assert db.conn.execute("SELECT name FROM products").fetchone()["name"] == "rami renamed"


def test_outdated_database_file_is_rejected(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE products (barcode TEXT PRIMARY KEY)")
    conn.close()

    with pytest.raises(SchemaVersionError):
        DatabaseManager(path)


def test_new_database_records_schema_version(db):
    assert db.conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


def owner(db, barcode):
    row = db.conn.execute("SELECT name, name_chain_id FROM products WHERE barcode = ?", (barcode,)).fetchone()
    return row["name_chain_id"], row["name"]


def test_name_is_handed_over_when_the_owner_stops_selling(db):
    sync(db, RAMI, {"7290004131074": (6.0, "rami spelling"), "7290000000024": 5.5})
    sync(db, SHUFERSAL, {"7290004131074": (6.2, "shufersal spelling")})

    result = sync(db, RAMI, {"7290000000024": 5.5}, date="2026-10-02")

    assert (result.deleted, result.names_handed_over) == (1, 1)
    assert owner(db, "7290004131074") == (SHUFERSAL.chain_id, "rami spelling")


def test_new_owner_updates_the_name_even_if_its_snapshot_is_unchanged(db):
    sync(db, RAMI, {"7290004131074": (6.0, "rami spelling"), "7290000000024": 5.5})
    sync(db, SHUFERSAL, {"7290004131074": (6.2, "shufersal spelling")})
    sync(db, RAMI, {"7290000000024": 5.5}, date="2026-10-02")

    # Shufersal's file is identical to yesterday's, which would normally be skipped.
    result = sync(db, SHUFERSAL, {"7290004131074": (6.2, "shufersal spelling")}, date="2026-10-02")

    assert not result.skipped and result.products_written == 1
    assert owner(db, "7290004131074") == (SHUFERSAL.chain_id, "shufersal spelling")


def test_product_nobody_sells_keeps_its_owner(db):
    sync(db, RAMI, {"7290004131074": (6.0, "rami spelling"), "7290000000024": 5.5})

    result = sync(db, RAMI, {"7290000000024": 5.5}, date="2026-10-02")

    assert result.names_handed_over == 0
    assert owner(db, "7290004131074") == (RAMI.chain_id, "rami spelling")


def test_owner_still_selling_at_another_branch_keeps_the_name(db):
    rami_other = RAMI.model_copy(update={"branch_id": "040", "branch_name": "סניף נוסף"})
    sync(db, RAMI, {"7290004131074": (6.0, "rami spelling"), "7290000000024": 5.5})
    sync(db, rami_other, {"7290004131074": 6.1})
    sync(db, SHUFERSAL, {"7290004131074": (6.2, "shufersal spelling")})

    result = sync(db, RAMI, {"7290000000024": 5.5}, date="2026-10-02")

    assert result.names_handed_over == 0
    assert owner(db, "7290004131074")[0] == RAMI.chain_id


def test_store_brands_are_stored_and_marked(db):
    products, prices = snapshot(RAMI, {"7290000000017": (5.9, "חלב 3% רמי לוי")})
    products = [products[0].model_copy(update={"is_private_label": True, "manufacturer": "רמי לוי"})]

    db.sync_branch(RAMI, products, prices, "2026-10-01")

    row = db.conn.execute("SELECT is_private_label, manufacturer FROM products").fetchone()
    assert (row["is_private_label"], row["manufacturer"]) == (1, "רמי לוי")


def test_nlp_assigned_brand_and_category_survive_resync(db):
    sync(db, RAMI, {"7290004131074": (6.0, "חלב תנובה 3%")})
    db.conn.execute("UPDATE products SET brand = 'tnuva', canonical_category = 'milk_3pct_1l'")

    sync(db, RAMI, {"7290004131074": (6.4, "חלב תנובה 3% 1 ל")}, date="2026-10-02")

    row = db.conn.execute("SELECT name, brand, canonical_category FROM products").fetchone()
    assert (row["name"], row["brand"], row["canonical_category"]) == ("חלב תנובה 3% 1 ל", "tnuva", "milk_3pct_1l")
