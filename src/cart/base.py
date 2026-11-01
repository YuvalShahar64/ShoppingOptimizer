"""
What every chain's cart adapter shares: the items to put in a cart, taken from
the optimizer's result, and the report of what the chain's site actually took.
"""
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


class CartError(Exception):
    """The chain's site refused or failed a step of filling the cart."""


class AddressError(CartError):
    """The delivery address can't be found on the chain's site."""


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


@dataclass
class FillReport:
    cart_id: str
    address: str
    added: List[Dict[str, Any]] = field(default_factory=list)
    not_added: List[Dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "status": "filled" if self.added else "empty",
            "cart_id": self.cart_id,
            "address": self.address,
            "site_subtotal": round(sum(a["site_cost"] or 0 for a in self.added), 2),
            "added": self.added,
            "not_added": self.not_added,
        }


def cart_items(chain_result: Dict[str, Any]) -> List[CartItem]:
    """The products of one chain in the optimizer's result."""
    return [
        CartItem(barcode=p["barcode"], name=p["name"], quantity=p["quantity"],
                 quantity_unit=p["quantity_unit"], cost=p["cost"])
        for line in chain_result["items"] for p in line["products"]
    ]
