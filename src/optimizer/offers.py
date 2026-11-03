"""
Reads the database to find, for each shopping-list line, the cheapest way to
buy it at every chain with fresh prices. Lines no chain can serve are set
aside with the reason, so the rest of the list can still be optimized.

For each line, in order:
1. the products it points at (its category or barcodes)   -> else no_match
2. of those, the ones of the line's brand, if it names one -> else brand_not_sold
3. their current prices at any chain                       -> else not_sold
4. where the chain delivers them to the shopper's address  -> else not_in_stock
   (the line's `unavailable`, set by the stock check)
5. at chains whose prices are fresh                        -> else stale_data
6. in a form the line can be bought in                     -> else unit_mismatch

Each offer carries the chain's deals on that product that apply today: active
on today's date, and member-only deals only where the configured club
membership (optimizer.delivery.<chain>.club_member) says so.
"""
import datetime
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from src.chains import LABELS_BY_CHAIN_ID
from src.config import settings
from src.db.database import DatabaseManager
from src.optimizer.basket import BasketLine
from src.optimizer.purchase import Deal, Offer, PurchasePlan, plan_purchase

REASONS = {
    "no_match": "We couldn't find anything matching this item",
    "brand_not_sold": "No chain sells this item from the brand you asked for",
    "not_sold": "This product exists, but no chain sells it right now",
    "not_in_stock": "Not sold for delivery to your address",
    "stale_data": "Only chains with outdated prices sell this",
    "unit_mismatch": "Sold, but not in the form you asked for (by weight / in measurable packs / per package)",
}


@dataclass
class Chain:
    chain_id: str
    chain_name: str
    branch_id: str
    branch_name: str
    snapshot_date: str
    is_fresh: bool


@dataclass
class UnavailableItem:
    line: BasketLine
    reason: str

    @property
    def message(self) -> str:
        return REASONS[self.reason]


@dataclass
class LineOffers:
    line: BasketLine
    # chain_id -> the cheapest way to buy the line there; chains that can't serve it are absent.
    plans: Dict[str, PurchasePlan]


@dataclass
class OfferTable:
    chains: List[Chain]
    lines: List[LineOffers] = field(default_factory=list)
    unavailable: List[UnavailableItem] = field(default_factory=list)

    @property
    def warnings(self) -> List[str]:
        return [
            f"{c.chain_name} prices are from {c.snapshot_date}, older than "
            f"{settings.optimizer.max_price_age_days} days; it was left out"
            for c in self.chains if not c.is_fresh
        ]


def build_offers(
    db: DatabaseManager, lines: List[BasketLine], today: Optional[datetime.date] = None
) -> OfferTable:
    """`today` defaults to this machine's date (the chains publish on Israel time)."""
    today = today or datetime.date.today()
    chains = _chains(db, today)
    fresh = {c.chain_id for c in chains if c.is_fresh}
    table = OfferTable(chains)

    for line in lines:
        plans, reason = _plans_for(db, line, fresh, today)
        if reason:
            table.unavailable.append(UnavailableItem(line, reason))
        else:
            table.lines.append(LineOffers(line, plans))
    return table


def _chains(db: DatabaseManager, today: datetime.date) -> List[Chain]:
    max_age = settings.optimizer.max_price_age_days
    chains = []
    for row in db.synced_branches():
        age = (today - datetime.date.fromisoformat(row["snapshot_date"])).days
        chains.append(Chain(
            row["chain_id"], row["chain_name"], row["branch_id"], row["branch_name"],
            row["snapshot_date"], is_fresh=age < max_age,
        ))
    return chains


def _plans_for(db: DatabaseManager, line: BasketLine, fresh: set, today: datetime.date) -> tuple:
    products = db.find_products(category=line.category, barcodes=line.barcodes)
    if not products:
        return {}, "no_match"

    if line.brand is not None:
        wanted = _normalize_brand(line.brand)
        products = [p for p in products if _normalize_brand(p["brand"]) == wanted]
        if not products:
            return {}, "brand_not_sold"

    listings = db.listings([p["barcode"] for p in products])
    if not listings:
        return {}, "not_sold"
    listings = [row for row in listings if row["barcode"] not in line.unavailable.get(row["chain_id"], ())]
    if not listings:
        return {}, "not_in_stock"

    deals = _deals(db, [row["barcode"] for row in listings if row["chain_id"] in fresh], today)
    by_chain: Dict[str, List[Offer]] = {}
    for row in listings:
        if row["chain_id"] in fresh:
            by_chain.setdefault(row["chain_id"], []).append(Offer(
                row["barcode"], row["name"], row["price"], bool(row["is_weighted"]), row["unit"], row["pack_size"],
                deals.get((row["chain_id"], row["branch_id"], row["barcode"]), ()),
            ))
    if not by_chain:
        return {}, "stale_data"

    plans = {}
    for chain_id, offers in by_chain.items():
        plan = plan_purchase(line, offers)
        if plan is not None:
            plans[chain_id] = plan
    if not plans:
        return {}, "unit_mismatch"
    return plans, None


def _deals(db: DatabaseManager, barcodes: List[str], today: datetime.date) -> Dict[tuple, tuple]:
    """(chain_id, branch_id, barcode) -> the deals that apply today."""
    day = today.isoformat()
    deals: Dict[tuple, list] = {}
    for row in db.promotions_for(sorted(set(barcodes))):
        if not row["starts_at"][:10] <= day <= row["ends_at"][:10]:
            continue
        if row["member_only"] and not _is_member(row["chain_id"]):
            continue
        deals.setdefault((row["chain_id"], row["branch_id"], row["barcode"]), []).append(Deal(
            row["promotion_id"], row["description"], row["kind"], row["min_qty"],
            row["discounted_price"], row["discount_rate"], row["paid_qty"], row["max_uses"],
        ))
    return {key: tuple(found) for key, found in deals.items()}


def _is_member(chain_id: str) -> bool:
    label = LABELS_BY_CHAIN_ID.get(chain_id)
    terms = settings.optimizer.delivery.get(label) if label else None
    return bool(terms and terms.club_member)


def _normalize_brand(brand: str) -> str:
    return brand.strip().lower()
