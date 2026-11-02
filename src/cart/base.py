"""
What every chain's cart adapter shares: the items to put in a cart, taken from
the optimizer's result, and the report of what the chain's site actually took.
"""
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


class CartError(Exception):
    """The chain's site refused or failed a step of filling the cart."""


class AddressError(CartError):
    """The delivery address can't be found on the chain's site, or the shopper
    didn't confirm the closest one it knows."""


@dataclass(frozen=True)
class CartItem:
    """One product of the optimizer's result, to be put in a chain's cart."""
    barcode: str
    name: str
    # Kilos for weighed products, else packages.
    quantity: float
    quantity_unit: str
    # What the optimizer expects it to cost, in NIS.
    cost: float


@dataclass(frozen=True)
class CartLine:
    """A line of the cart as the chain's site shows it."""
    code: str
    quantity: float
    # NIS; None if the site shows no price.
    price: Optional[float]
    in_stock: bool
    name: str = ""
    # The line's position in the cart, which the site's update requests address.
    entry_number: int = 0


@dataclass
class FillReport:
    address: str
    # How the address was inferred from one the site doesn't know, as the shopper confirmed.
    address_notes: List[str] = field(default_factory=list)
    added: List[Dict[str, Any]] = field(default_factory=list)
    # Products that can't be bought for this address; they're taken out of the result.
    removed: List[Dict[str, Any]] = field(default_factory=list)
    # Lines that were in the account's cart before this run; left as they are,
    # so they're ordered too (those in stock).
    existing: List[Dict[str, Any]] = field(default_factory=list)
    # Lines that were in the cart before this run and were removed (--clear-cart).
    cleared: List[Dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "status": "filled" if self.added else "empty",
            "address": self.address,
            "address_notes": self.address_notes,
            "site_subtotal": round(sum(a["site_cost"] or 0 for a in self.added), 2),
            "added": self.added,
            "removed": self.removed,
            "existing": self.existing,
            "cleared": self.cleared,
        }


def cart_items(chain_result: Dict[str, Any]) -> List[CartItem]:
    """The products of one chain in the optimizer's result."""
    return [
        CartItem(barcode=p["barcode"], name=p["name"], quantity=p["quantity"],
                 quantity_unit=p["quantity_unit"], cost=p["cost"])
        for line in chain_result["items"] for p in line["products"]
    ]


def remove_products(result: Dict[str, Any], chain: Dict[str, Any], barcodes: List[str]) -> None:
    """Takes products out of one chain of an optimizer result, and updates its
    totals. A basket line left with no products moves to unavailable_items."""
    gone = set(barcodes)
    if not gone:
        return
    kept_items = []
    for item in chain["items"]:
        products = [p for p in item["products"] if p["barcode"] not in gone]
        if products:
            if len(products) < len(item["products"]):
                item["products"] = products
                item["cost"] = _sum(p["cost"] for p in products)
            kept_items.append(item)
        else:
            result.setdefault("unavailable_items", []).append({
                "item": item["item"], "reason": "not_in_stock",
                "message": f"{chain['chain_name']} can't deliver it to this address"})
    chain["items"] = kept_items
    chain["subtotal"] = _sum(item["cost"] for item in kept_items)
    summary = result.get("summary")
    if summary is not None:
        summary["groceries_total"] = _sum(c["subtotal"] for c in result["chains"])
        summary["grand_total"] = _sum([summary["groceries_total"], summary["delivery_total"]])
    if result.get("unavailable_items") and result.get("status") == "success":
        result["status"] = "partial"


def _sum(values) -> float:
    return round(sum(values), 2)
