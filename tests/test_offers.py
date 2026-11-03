import datetime

import pytest
from pydantic import ValidationError

from src.db.database import DatabaseManager
from src.db.models import BranchModel, PriceRecordModel, ProductModel, PromotionItemModel, PromotionModel
from src.optimizer.basket import CountedLine, PackagedLine, WeighedLine
from src.optimizer.offers import REASONS, build_offers

RAMI = BranchModel(chain_id="7290058140886", chain_name="רמי לוי", branch_id="039",
                   branch_name="מרלוג אינטרנט", delivery_enabled=True)
SHUFERSAL = BranchModel(chain_id="7290027600007", chain_name="שופרסל", branch_id="413",
                        branch_name="שופרסל ONLINE", delivery_enabled=True)
TODAY = datetime.date(2026, 10, 9)


def product(barcode, name, *, category="", brand="", private=False, weighed=False, unit="ml", size=1000.0):
    return ProductModel(barcode=barcode, name=name, manufacturer="", canonical_category=category, brand=brand,
                        is_private_label=private, is_universal_barcode=not weighed,
                        is_weighted=weighed, unit=unit, pack_size=size)


# barcode -> (product, {"rami" / "shufersal": price})
CATALOG = {
    "tnuva": (product("tnuva", "חלב תנובה 3% 1 ל", category="milk_3pct", brand="tnuva"), {"rami": 7.2, "shufersal": 6.9}),
    "tara": (product("tara", "חלב טרה 3% 1 ל", category="milk_3pct", brand="tara"), {"rami": 7.0}),
    "rami_milk": (product("rami_milk", "חלב 3% רמי לוי 1 ל", category="milk_3pct", brand="rami_levy", private=True),
                  {"rami": 6.5}),
    "tomato_r": (product("tomato_r", "עגבניה", category="tomato", weighed=True, unit="g"), {"rami": 4.9}),
    "tomato_s": (product("tomato_s", "עגבניה", category="tomato", weighed=True, unit="g"), {"shufersal": 8.9}),
    "cherry_box": (product("cherry_box", "עגבניות שרי 500 גרם", category="cherry_tomato", unit="g", size=500.0),
                   {"rami": 9.0}),
    "eggs": (product("eggs", "ביצים 12 L", category="eggs_l_12", unit="unit", size=1.0), {"rami": 14.0, "shufersal": 14.2}),
    "delisted": (product("delisted", "שמן כמהין", category="truffle_oil"), {}),
}


@pytest.fixture
def db(tmp_path):
    with DatabaseManager(tmp_path / "test.db") as manager:
        for key, branch, date in (("rami", RAMI, "2026-10-09"), ("shufersal", SHUFERSAL, "2026-10-08")):
            items = [(p, prices[key]) for p, prices in CATALOG.values() if key in prices]
            manager.sync_branch(
                branch, [p for p, _ in items],
                [PriceRecordModel(barcode=p.barcode, chain_id=branch.chain_id, branch_id=branch.branch_id,
                                  price=price, date=date) for p, price in items],
                date,
            )
        # Products nobody sells are in the catalog without prices (e.g. delisted).
        manager.conn.execute(
            "INSERT INTO products (barcode, name, name_chain_id, manufacturer, canonical_category, brand, "
            "is_private_label, is_universal_barcode, is_weighted, unit, pack_size) "
            "VALUES ('delisted', 'שמן כמהין', ?, '', 'truffle_oil', '', 0, 1, 0, 'ml', 250)", (RAMI.chain_id,))
        # sync_branch never writes NLP fields, so set them as the NLP phase will.
        for barcode, (p, _) in CATALOG.items():
            manager.conn.execute("UPDATE products SET canonical_category = ?, brand = ? WHERE barcode = ?",
                                 (p.canonical_category, p.brand, barcode))
        yield manager


def milk(**kwargs):
    return PackagedLine(item="חלב 3%", pack_size=1, unit="ליטר", count=2, **{"category": "milk_3pct", **kwargs})


def costs(table, line_index=0):
    """{chain_name: cost in NIS} for one line."""
    names = {c.chain_id: c.chain_name for c in table.chains}
    return {names[chain]: plan.cost_agorot / 100 for chain, plan in table.lines[line_index].plans.items()}


def reasons(table):
    return {u.line.item: u.reason for u in table.unavailable}


def test_line_needs_exactly_one_of_category_or_barcodes():
    with pytest.raises(ValidationError, match="exactly one"):
        CountedLine(item="eggs", count=1)
    with pytest.raises(ValidationError, match="exactly one"):
        CountedLine(item="eggs", count=1, category="eggs", barcodes=["eggs"])


def test_each_chain_gets_its_cheapest_plan_and_store_brands_compete(db):
    table = build_offers(db, [milk()], today=TODAY)

    # Rami Levy's own brand (6.50) is cheapest there; Shufersal only has Tnuva.
    assert costs(table) == {"רמי לוי": 13.0, "שופרסל": 13.8}
    assert table.unavailable == []


def test_named_brand_limits_candidates(db):
    table = build_offers(db, [milk(brand="Tnuva ")], today=TODAY)

    assert costs(table) == {"רמי לוי": 14.4, "שופרסל": 13.8}


def test_naming_a_chain_brand_selects_its_store_brand(db):
    assert costs(build_offers(db, [milk(brand="rami_levy")], today=TODAY)) == {"רמי לוי": 13.0}


def test_lines_can_point_at_exact_barcodes(db):
    table = build_offers(db, [milk(category=None, barcodes=["tara"])], today=TODAY)

    assert costs(table) == {"רמי לוי": 14.0}


@pytest.mark.parametrize("line, reason", [
    (CountedLine(item="קוויאר", category="caviar", count=1), "no_match"),
    (CountedLine(item="לא קיים", barcodes=["nothing"], count=1), "no_match"),
    (PackagedLine(item="חלב יטבתה", category="milk_3pct", brand="yotvata", pack_size=1, unit="ליטר", count=1),
     "brand_not_sold"),
    (PackagedLine(item="שמן כמהין", category="truffle_oil", pack_size=250, unit='מ"ל', count=1), "not_sold"),
    (WeighedLine(item="עגבניות שרי", category="cherry_tomato", kg=1), "unit_mismatch"),
])
def test_missing_items_are_reported_with_the_reason(db, line, reason):
    table = build_offers(db, [line], today=TODAY)

    assert table.lines == []
    assert reasons(table) == {line.item: reason}
    assert table.unavailable[0].message == REASONS[reason]


def test_unavailable_lines_dont_stop_the_rest(db):
    lines = [WeighedLine(item="עגבניה", category="tomato", kg=1.5),
             CountedLine(item="קוויאר", category="caviar", count=1),
             CountedLine(item="ביצים", category="eggs_l_12", count=2)]

    table = build_offers(db, lines, today=TODAY)

    assert [l.line.item for l in table.lines] == ["עגבניה", "ביצים"]
    assert costs(table, 0) == {"רמי לוי": 7.35, "שופרסל": 13.35}
    assert reasons(table) == {"קוויאר": "no_match"}


def test_chain_with_old_prices_is_left_out_with_a_warning(db):
    # Shufersal's snapshot is from 2026-10-08: fresh on the 9th, two days old on the 10th.
    later = build_offers(db, [CountedLine(item="ביצים", category="eggs_l_12", count=1)],
                         today=datetime.date(2026, 10, 10))

    assert costs(later) == {"רמי לוי": 14.0}
    assert later.warnings == ["שופרסל prices are from 2026-10-08, older than 2 days; it was left out"]


def test_item_sold_only_by_stale_chains_is_reported(db):
    table = build_offers(db, [WeighedLine(item="עגבניה", category="tomato", kg=1)],
                         today=datetime.date(2026, 10, 20))

    assert reasons(table) == {"עגבניה": "stale_data"}


# --- Deals ----------------------------------------------------------------------

def promotion(promotion_id, barcodes, branch=RAMI, price=12.0, member_only=False,
              starts="2026-10-01T00:00", ends="2026-10-31T23:59", gift=()):
    return PromotionModel(
        chain_id=branch.chain_id, branch_id=branch.branch_id, promotion_id=promotion_id,
        description=f"2 ב-{price:g}", kind="bundle", min_qty=2, discounted_price=price,
        member_only=member_only, starts_at=starts, ends_at=ends, supported=True,
        items=[PromotionItemModel(barcode=b, is_gift=b in gift) for b in barcodes],
    )


def with_deals(db, branch, *promotions):
    db.sync_branch_promotions(branch, list(promotions), "2026-10-09")


def test_active_deal_lowers_the_line_cost(db):
    with_deals(db, RAMI, promotion("p1", ["tnuva"], price=12.0))

    table = build_offers(db, [milk(brand="tnuva")], today=TODAY)

    assert costs(table) == {"רמי לוי": 12.0, "שופרסל": 13.8}
    assert table.lines[0].plans[RAMI.chain_id].items[0].deal.promotion_id == "p1"


@pytest.mark.parametrize("deal", [
    promotion("future", ["tnuva"], starts="2026-10-10T00:00"),
    promotion("ended", ["tnuva"], ends="2026-10-08T23:59"),
    promotion("members", ["tnuva"], member_only=True),
    promotion("gift", ["tnuva"], gift=("tnuva",)),
])
def test_deals_that_dont_apply_today_are_ignored(db, deal):
    with_deals(db, RAMI, deal)

    assert costs(build_offers(db, [milk(brand="tnuva")], today=TODAY))["רמי לוי"] == 14.4


def test_member_only_deals_apply_to_club_members(db, monkeypatch):
    from src.config import settings
    monkeypatch.setattr(settings.optimizer.delivery["RamiLevy"], "club_member", True)
    with_deals(db, RAMI, promotion("members", ["tnuva"], member_only=True))

    assert costs(build_offers(db, [milk(brand="tnuva")], today=TODAY))["רמי לוי"] == 12.0


def test_a_chains_deal_never_applies_at_another_chain(db):
    with_deals(db, RAMI, promotion("p1", ["tnuva"], price=10.0))

    assert costs(build_offers(db, [milk(brand="tnuva")], today=TODAY))["שופרסל"] == 13.8


# Stock marks (set by the stock check, src/stock/): a product a chain doesn't
# deliver to the shopper's address is skipped at that chain only.

def eggs_line(**unavailable):
    return CountedLine(item="ביצים", barcodes=["eggs"], count=1,
                       unavailable={chain: ["eggs"] for chain in unavailable.values()})


def test_a_product_marked_at_one_chain_is_still_offered_at_the_other(db):
    assert costs(build_offers(db, [eggs_line(at=SHUFERSAL.chain_id)], today=TODAY)) == {"רמי לוי": 14.0}


def test_a_line_marked_at_every_chain_that_sells_it_is_not_in_stock(db):
    line = CountedLine(item="ביצים", barcodes=["eggs"], count=1,
                       unavailable={RAMI.chain_id: ["eggs"], SHUFERSAL.chain_id: ["eggs"]})

    table = build_offers(db, [line], today=TODAY)

    assert reasons(table) == {"ביצים": "not_in_stock"} and REASONS["not_in_stock"]


def test_a_category_line_skips_only_the_marked_product(db):
    # Shufersal sells only Tnuva in this category; with it marked there, only Rami Levy can serve the line.
    line = milk(unavailable={SHUFERSAL.chain_id: ["tnuva"]})

    assert set(costs(build_offers(db, [line], today=TODAY))) == {"רמי לוי"}


def test_the_optimizer_moves_a_marked_product_to_the_chain_that_has_it(db):
    from src.optimizer.core import optimize
    line = PackagedLine(item="חלב 3%", barcodes=["tnuva"], pack_size=1, unit="ליטר", count=2,
                        unavailable={SHUFERSAL.chain_id: ["tnuva"]})

    unmarked = optimize(build_offers(db, [line.model_copy(update={"unavailable": {}})], today=TODAY))
    marked = optimize(build_offers(db, [line], today=TODAY))

    assert [c["chain_id"] for c in unmarked["chains"]] == [SHUFERSAL.chain_id]  # cheaper there
    assert [c["chain_id"] for c in marked["chains"]] == [RAMI.chain_id]


def test_a_stock_mark_must_name_the_lines_own_barcodes():
    with pytest.raises(ValidationError, match="aren't the line's"):
        CountedLine(item="ביצים", barcodes=["eggs"], count=1, unavailable={RAMI.chain_id: ["milk"]})
