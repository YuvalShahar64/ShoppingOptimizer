"""
Reads the chains' PromoFull rows (as il-supermarket-parser yields them) into
PromotionModel deals.

The chains lay the same information out differently:
- Rami Levy: one flat record per deal (terms + item list).
- Shufersal: the terms sit on each item, inside one or more "groups".
Each chain's reader turns its layout into a common RawDeal; decode() then
works out what kind of deal it is from the fields alone, and accepts it only
if the deal's own description agrees ("2 יח' ב-55" for 2 units for 55 NIS).
Deals it can't decode safely are kept, marked unsupported with the reason, so
the optimizer never applies a saving we aren't sure of.

Skipped entirely: coupons (personal, not for everyone), test deals and deals
that have already ended.
"""
import ast
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from src.db.models import PromotionItemModel, PromotionModel

logger = logging.getLogger(__name__)

# The Shufersal parser writes this for empty XML elements.
_EMPTY = {"", "NO_BODY", "None"}
# An item code standing for the whole basket rather than a product.
BASKET_ITEM_CODE = "0000000000000"
_TEST_MARKERS = ("טסט", "test")
_COUPON_MARKER = "קופון"


@dataclass
class RawItem:
    code: str
    is_gift: bool = False
    is_weighted: bool = False


@dataclass
class RawDeal:
    promotion_id: str
    description: str
    min_qty: Optional[float]
    discounted_price: Optional[float]
    discount_rate: Optional[float]
    max_uses: Optional[int]
    member_only: bool
    is_coupon: bool
    starts_at: str
    ends_at: str
    items: List[RawItem]
    # Set by a chain reader when the deal is a shape we don't support.
    unsupported_reason: str = ""
    extras: Dict[str, Any] = field(default_factory=dict)


# --- Chain readers ----------------------------------------------------------------

def read_rami_levy(row: Dict[str, Any]) -> RawDeal:
    restrictions = _as_dict(row.get("additionalrestrictions"))
    items = [
        RawItem(_text(i.get("itemcode")), is_gift=_text(i.get("isgiftitem")) == "1")
        for i in _as_list(_as_dict(row.get("promotionitems")).get("item"))
    ]
    deal = RawDeal(
        promotion_id=_text(row.get("promotionid")),
        description=_text(row.get("promotiondescription")),
        min_qty=_number(row.get("minqty")),
        discounted_price=_number(row.get("discountedprice")),
        discount_rate=_number(row.get("discountrate")),
        max_uses=_positive_int(row.get("maxqty")),
        member_only=_member_only(_club_ids(restrictions.get("clubs"))),
        is_coupon=_text(restrictions.get("additionaliscoupon")) == "1",
        starts_at=_datetime(row.get("promotionstartdate"), row.get("promotionstarthour")),
        ends_at=_datetime(row.get("promotionenddate"), row.get("promotionendhour")),
        items=items,
    )
    if _text(restrictions.get("additionalistotal")) == "1":
        deal.unsupported_reason = "discount on the basket total"
    return deal


def read_shufersal(row: Dict[str, Any]) -> RawDeal:
    groups = _as_list(_as_dict(row.get("groups")).get("group"))
    group = _as_dict(groups[0]) if groups else {}
    items = [_as_dict(i) for i in _as_list(_as_dict(group.get("promotionitems")).get("promotionitem"))]
    terms = items[0] if items else {}
    deal = RawDeal(
        promotion_id=_text(row.get("promotionid")),
        description=_text(row.get("promotiondescription")),
        min_qty=_number(terms.get("minqty")),
        discounted_price=_number(terms.get("discountedprice")),
        discount_rate=_number(terms.get("discountrate")),
        max_uses=_positive_int(row.get("redemptionlimit")),
        member_only=_member_only([_text(row.get("clubid")).split(" ")[0]]),
        is_coupon=_text(row.get("additionaliscoupon")) == "1",
        starts_at=_text(row.get("promotionstartdatetime"))[:16],
        ends_at=_text(row.get("promotionenddatetime"))[:16],
        items=[RawItem(_text(i.get("itemcode")), is_weighted=_text(i.get("bisweighted")) == "1") for i in items],
    )
    term_fields = ("rewardtype", "minqty", "discountedprice", "discountrate")
    if len(groups) > 1:
        deal.unsupported_reason = "several item groups (buy from one, discount on another)"
    elif _number(group.get("minpurchaseamount")):
        deal.unsupported_reason = "needs a minimum purchase amount"
    elif any(tuple(_text(i.get(f)) for f in term_fields) != tuple(_text(terms.get(f)) for f in term_fields) for i in items):
        deal.unsupported_reason = "items have different terms"
    return deal


READERS: Dict[str, Callable[[Dict[str, Any]], RawDeal]] = {
    "RamiLevy": read_rami_levy,
    "Shufersal": read_shufersal,
}


# --- Decoding ---------------------------------------------------------------------

def decode(deal: RawDeal) -> Tuple[Optional[str], Dict[str, Any], str]:
    """
    (kind, deal fields, unsupported reason). The kind comes from the fields;
    the description must agree, or the deal is unsupported.
    """
    if deal.unsupported_reason:
        return None, {}, deal.unsupported_reason
    if not deal.items:
        return None, {}, "no items"
    if any(i.code == BASKET_ITEM_CODE for i in deal.items):
        return None, {}, "applies to the whole basket"

    text = deal.description
    numbers = _numbers(text)
    qty, price, rate = deal.min_qty, deal.discounted_price, deal.discount_rate
    weighed = any(i.is_weighted for i in deal.items)

    if rate and "%" in text:
        if not _mentions(numbers, rate):
            return None, {}, f"description doesn't mention {rate:g}%"
        return "percent_off", {"discount_rate": rate, "min_qty": qty or 1}, ""

    x_plus_y = re.search(r"(\d+)\s*\+\s*(\d+)", text)
    if x_plus_y and not price:
        paid, free = int(x_plus_y.group(1)), int(x_plus_y.group(2))
        if qty != paid + free:
            return None, {}, f"description says {paid}+{free} but the minimum quantity is {qty:g}"
        return "buy_x_get_y", {"min_qty": qty, "paid_qty": paid}, ""

    if price and qty:
        if not _mentions(numbers, price):
            return None, {}, f"description doesn't mention the price {price:g}"
        if weighed:
            if qty != 1 and not _mentions(numbers, qty):
                return None, {}, f"description doesn't mention the weight {qty:g}"
            return "weighed_price", {"min_qty": qty, "discounted_price": round(price / qty, 2)}, ""
        if qty != int(qty):
            return None, {}, f"fractional quantity {qty:g} for packaged items"
        if qty > 1 and not _mentions(numbers, qty):
            return None, {}, f"description doesn't mention the quantity {qty:g}"
        return "bundle", {"min_qty": qty, "discounted_price": price}, ""

    return None, {}, "unrecognized deal"


def to_promotions(
    rows: List[Dict[str, Any]],
    chain: str,
    chain_id: str,
    branch_id: str,
    snapshot_date: str,
    resolve_barcode: Callable[[str], str],
) -> Tuple[List[PromotionModel], Dict[str, int]]:
    """The deals of one branch's PromoFull rows, and how many were skipped and why."""
    read = READERS[chain]
    promotions: Dict[str, PromotionModel] = {}
    skipped: Dict[str, int] = {}
    for row in rows:
        try:
            deal = read(row)
        except (ValueError, SyntaxError, TypeError, AttributeError) as error:
            logger.debug("Unreadable promotion row %s: %s", row.get("promotionid"), error)
            skipped["unreadable"] = skipped.get("unreadable", 0) + 1
            continue
        reason = _skip_reason(deal, snapshot_date)
        if reason:
            skipped[reason] = skipped.get(reason, 0) + 1
            continue
        kind, terms, unsupported = decode(deal)
        items: Dict[str, PromotionItemModel] = {}
        for item in deal.items:
            barcode = resolve_barcode(item.code)
            listed_as_gift = barcode in items and items[barcode].is_gift
            items[barcode] = PromotionItemModel(barcode=barcode, is_gift=item.is_gift or listed_as_gift)
        promotions[deal.promotion_id] = PromotionModel(
            chain_id=chain_id,
            branch_id=branch_id,
            promotion_id=deal.promotion_id,
            description=deal.description,
            kind=kind,
            max_uses=deal.max_uses,
            member_only=deal.member_only,
            starts_at=deal.starts_at,
            ends_at=deal.ends_at,
            supported=kind is not None,
            unsupported_reason=unsupported,
            items=list(items.values()),
            **terms,
        )
    return list(promotions.values()), skipped


def _skip_reason(deal: RawDeal, snapshot_date: str) -> str:
    lowered = deal.description.lower()
    if deal.is_coupon or _COUPON_MARKER in deal.description:
        return "coupon"
    if any(marker in lowered for marker in _TEST_MARKERS):
        return "test deal"
    if not deal.promotion_id or not deal.starts_at or not deal.ends_at:
        return "missing id or dates"
    if deal.ends_at[:10] < snapshot_date:
        return "ended"
    return ""


# --- Helpers ----------------------------------------------------------------------

def _as_dict(value: Any) -> Dict[str, Any]:
    if isinstance(value, str):
        # The parser stringifies large nested elements; they're Python literals.
        value = ast.literal_eval(value) if value.strip().startswith("{") else {}
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> List[Any]:
    if value is None or value == "":
        return []
    return value if isinstance(value, list) else [value]


def _club_ids(clubs: Any) -> List[str]:
    ids = []
    for club in _as_list(_as_dict(clubs).get("clubid") if not isinstance(clubs, list) else clubs):
        ids.append(_text(club.get("clubid") if isinstance(club, dict) else club))
    return ids or ["0"]


def _member_only(club_ids: List[str]) -> bool:
    # Club 0 is "all customers"; any other club is a membership.
    return "0" not in club_ids


def _text(value: Any) -> str:
    text = "" if value is None else str(value).strip()
    return "" if text in _EMPTY else text


def _number(value: Any) -> Optional[float]:
    try:
        number = float(_text(value))
    except ValueError:
        return None
    return number if number > 0 else None


def _positive_int(value: Any) -> Optional[int]:
    number = _number(value)
    return int(number) if number and number >= 1 else None


def _datetime(date: Any, hour: Any) -> str:
    date, hour = _text(date), _text(hour)
    return f"{date}T{(hour or '00:00')[:5]}" if date else ""


def _numbers(text: str) -> List[float]:
    return [float(n) for n in re.findall(r"\d+(?:\.\d+)?", text)]


def _mentions(numbers: List[float], value: float) -> bool:
    return any(abs(n - value) < 0.005 for n in numbers)
