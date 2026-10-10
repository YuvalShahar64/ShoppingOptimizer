import pytest

from src.db.database import DatabaseManager, SnapshotTooSmallError
from src.db.models import BranchModel, PromotionItemModel, PromotionModel
from src.pipeline.promotions import read_rami_levy, read_shufersal, to_promotions

RAMI = BranchModel(chain_id="7290058140886", chain_name="רמי לוי", branch_id="039",
                   branch_name="מרלוג אינטרנט", delivery_enabled=True)


def rami_row(description="פרסיל ג'ל לכביסה 2 יח' ב-55 ש\"ח", minqty="2", price="55", rate="0.00",
             items=("7290016509830", "7290016509823"), clubs="0", coupon="0", istotal="0",
             end="2026-10-14", stringified=False, maxqty="0"):
    item_list = {"item": [{"itemcode": c, "isgiftitem": "0", "itemtype": "1"} for c in items]}
    return {
        "promotionid": "910370951", "promotiondescription": description,
        "promotionstartdate": "2026-09-23", "promotionstarthour": "00:00:00",
        "promotionenddate": end, "promotionendhour": "23:59:00",
        "rewardtype": "1", "discountrate": rate, "minqty": minqty, "maxqty": maxqty, "discountedprice": price,
        "additionalrestrictions": {"additionaliscoupon": coupon, "additionalgiftcount": "0",
                                   "clubs": {"clubid": clubs}, "additionalistotal": istotal},
        "promotionitems": str(item_list) if stringified else item_list,
    }


def shufersal_item(code="7290003632473", minqty="3.00", price="20.00", rate="NO_BODY", weighted="0"):
    return {"itemcode": code, "itemtype": "1", "rewardtype": "10", "minqty": minqty, "maxqty": "NO_BODY",
            "discountrate": rate, "discountedprice": price, "discountedpricepermida": "NO_BODY", "bisweighted": weighted}


def shufersal_row(description="ב3-ב 20 שח דג אמנון שלם קפוא", items=None, groups=None, club="0 - כלל הלקוחות",
                  coupon="0", min_purchase="NO_BODY", limit="0"):
    group = {"groupid": "1", "minpurchaseamount": min_purchase, "discounttype": "NO_BODY",
             "promotionitems": {"promotionitem": items if items is not None else shufersal_item()}}
    return {
        "promotionid": "4572383", "promotiondescription": description,
        "promotionstartdatetime": "2026-09-27T00:00:00.000", "promotionenddatetime": "2026-10-31T02:59:00.000",
        "redemptionlimit": limit, "clubid": club, "additionaliscoupon": coupon,
        "groups": {"group": groups if groups is not None else group},
    }


def decode_one(row, chain="RamiLevy", resolve=lambda code: code, date="2026-10-06"):
    promotions, skipped = to_promotions([row], chain, "c", "b", date, resolve)
    return (promotions[0] if promotions else None), skipped


# --- Readers ----------------------------------------------------------------------

def test_rami_levy_reader_handles_items_given_as_text():
    deal = read_rami_levy(rami_row(stringified=True))

    assert [i.code for i in deal.items] == ["7290016509830", "7290016509823"]
    assert (deal.min_qty, deal.discounted_price, deal.starts_at, deal.ends_at) == (2, 55, "2026-09-23T00:00", "2026-10-14T23:59")


def test_shufersal_reader_takes_terms_from_its_items():
    deal = read_shufersal(shufersal_row(limit="2"))

    assert (deal.min_qty, deal.discounted_price, deal.max_uses) == (3, 20, 2)
    assert (deal.starts_at, deal.ends_at) == ("2026-09-27T00:00", "2026-10-31T02:59")


# --- Decoding ---------------------------------------------------------------------

def test_x_for_y_is_a_bundle():
    promotion, _ = decode_one(rami_row())

    assert (promotion.kind, promotion.min_qty, promotion.discounted_price, promotion.supported) == ("bundle", 2, 55, True)


def test_single_unit_sale_price_is_a_bundle_of_one():
    promotion, _ = decode_one(rami_row(description="לבבות דקל פרוס ב-4.90 ש\"ח", minqty="1", price="4.90"))

    assert (promotion.kind, promotion.min_qty, promotion.discounted_price) == ("bundle", 1, 4.9)


def test_percent_off():
    row = shufersal_row(description="בי 25% הנחה -ARDELL", items=shufersal_item(minqty="1.00", price="NO_BODY", rate="25"))

    promotion, _ = decode_one(row, chain="Shufersal")

    assert (promotion.kind, promotion.discount_rate, promotion.min_qty) == ("percent_off", 25, 1)


def test_two_plus_one():
    promotion, _ = decode_one(rami_row(description="מגוון מוצרים 2+1 מתנה !", minqty="3", price="0"))

    assert (promotion.kind, promotion.min_qty, promotion.paid_qty) == ("buy_x_get_y", 3, 2)


def test_weighed_deal_is_a_price_per_kilo():
    row = shufersal_row(description="שוקיים עוף ב-19.90 לק\"ג",
                        items=shufersal_item(minqty="1.00", price="19.90", weighted="1"))

    promotion, _ = decode_one(row, chain="Shufersal")

    assert (promotion.kind, promotion.min_qty, promotion.discounted_price) == ("weighed_price", 1, 19.9)


@pytest.mark.parametrize("row, chain, reason", [
    (rami_row(description="חטיפים 2 יח' ב-15.ש\"ח", price="15.9"), "RamiLevy", "doesn't mention the price"),
    (rami_row(description="ארוחת פסטה ב-11.90", price="11.90"), "RamiLevy", "doesn't mention the quantity"),
    (rami_row(description="מגוון 2+1 מתנה", minqty="2", price="0"), "RamiLevy", "says 2+1"),
    (rami_row(istotal="1"), "RamiLevy", "basket total"),
    (shufersal_row(description="ב2-ב58 כרעיים עוף", items=shufersal_item(minqty="1.50", price="43.50", weighted="1")),
     "Shufersal", "doesn't mention the price"),
    (shufersal_row(groups=[{"groupid": "1", "promotionitems": {"promotionitem": shufersal_item()}},
                           {"groupid": "2", "promotionitems": {"promotionitem": shufersal_item()}}]),
     "Shufersal", "several item groups"),
    (shufersal_row(min_purchase="50.00"), "Shufersal", "minimum purchase"),
    (shufersal_row(items=[shufersal_item(), shufersal_item(code="7290000000017", price="25.00")]),
     "Shufersal", "different terms"),
    (shufersal_row(items=shufersal_item(code="0000000000000")), "Shufersal", "whole basket"),
])
def test_deals_that_cant_be_decoded_safely_are_kept_unsupported(row, chain, reason):
    promotion, _ = decode_one(row, chain=chain)

    assert promotion.supported is False and promotion.kind is None
    assert reason in promotion.unsupported_reason


@pytest.mark.parametrize("row, chain, reason", [
    (rami_row(coupon="1"), "RamiLevy", "coupon"),
    (shufersal_row(description="קופון דבש לחיץ 500 גרם - מתנה"), "Shufersal", "coupon"),
    (shufersal_row(description="קופון אישי ביסלי גריל- טסט"), "Shufersal", "coupon"),
    (rami_row(description="מבצע טסט 2 ב-55"), "RamiLevy", "test deal"),
    (rami_row(end="2026-10-01"), "RamiLevy", "ended"),
])
def test_coupons_tests_and_ended_deals_are_skipped(row, chain, reason):
    promotion, skipped = decode_one(row, chain=chain)

    assert promotion is None and skipped == {reason: 1}


def test_member_only_deals_are_marked():
    assert decode_one(rami_row(clubs="2"))[0].member_only is True
    assert decode_one(rami_row(clubs="0"))[0].member_only is False
    assert decode_one(shufersal_row(club="3 - מועדון לקוחות"), chain="Shufersal")[0].member_only is True
    assert decode_one(shufersal_row(), chain="Shufersal")[0].member_only is False


def test_item_codes_are_translated_to_our_barcodes():
    known = {"rami_levy_100"}

    def resolve(code):
        return code if code in known else (f"rami_levy_{code}" if f"rami_levy_{code}" in known else code)

    promotion, _ = decode_one(rami_row(items=("100", "7290016509830")), resolve=resolve)

    assert [i.barcode for i in promotion.items] == ["rami_levy_100", "7290016509830"]


# --- Database sync ----------------------------------------------------------------

def deal(promotion_id, price=55.0, barcodes=("7290016509830",)):
    return PromotionModel(
        chain_id=RAMI.chain_id, branch_id=RAMI.branch_id, promotion_id=promotion_id,
        description=f"2 ב-{price:g}", kind="bundle", min_qty=2, discounted_price=price,
        member_only=False, starts_at="2026-09-23T00:00", ends_at="2026-10-14T23:59",
        supported=True, items=[PromotionItemModel(barcode=b) for b in barcodes],
    )


@pytest.fixture
def db(tmp_path):
    with DatabaseManager(tmp_path / "test.db") as manager:
        yield manager


def stored(db):
    rows = db.conn.execute("SELECT promotion_id, discounted_price FROM promotions ORDER BY promotion_id")
    return {r["promotion_id"]: r["discounted_price"] for r in rows}


def test_promotions_sync_inserts_updates_and_deletes_only_what_changed(db):
    db.sync_branch_promotions(RAMI, [deal("a"), deal("b"), deal("c")], "2026-10-06")

    result = db.sync_branch_promotions(RAMI, [deal("a"), deal("b", price=50.0), deal("d")], "2026-10-07")

    assert (result.inserted, result.updated, result.deleted, result.unchanged) == (1, 1, 1, 1)
    assert stored(db) == {"a": 55.0, "b": 50.0, "d": 55.0}


def test_ended_deal_takes_its_items_with_it(db):
    db.sync_branch_promotions(RAMI, [deal("a", barcodes=("x", "y")), deal("b")], "2026-10-06")

    db.sync_branch_promotions(RAMI, [deal("b")], "2026-10-07")

    assert db.conn.execute("SELECT COUNT(*) FROM promotion_items WHERE promotion_id = 'a'").fetchone()[0] == 0


def test_identical_promotions_snapshot_is_skipped(db):
    db.sync_branch_promotions(RAMI, [deal("a")], "2026-10-06")

    result = db.sync_branch_promotions(RAMI, [deal("a")], "2026-10-07")

    assert result.skipped
    assert db.conn.execute("SELECT snapshot_date FROM promotion_syncs").fetchone()[0] == "2026-10-07"


def test_empty_promotions_snapshot_is_refused_while_deals_are_stored(db):
    db.sync_branch_promotions(RAMI, [deal("a")], "2026-10-06")

    with pytest.raises(SnapshotTooSmallError):
        db.sync_branch_promotions(RAMI, [], "2026-10-07")

    assert stored(db) == {"a": 55.0}


def test_promotions_for_another_branch_are_rejected(db):
    other = deal("a").model_copy(update={"branch_id": "040"})

    with pytest.raises(ValueError):
        db.sync_branch_promotions(RAMI, [other], "2026-10-06")
