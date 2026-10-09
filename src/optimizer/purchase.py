"""
How much to buy: for one shopping-list line and one chain's matching products
(offers), the cheapest way to buy what the line asks for.

- weighed line:  the cheapest weighed product, price per kg x kilos.
- packaged line: the cheapest combination of pack sizes that adds up to the
                 requested total exactly (e.g. 2 L as 1 x 2 L, 2 x 1 L or
                 1 x 1.5 L + 1 x 0.5 L). If no combination is exact, the
                 smallest total above it, and the plan says by how much.
- counted line:  the cheapest product sold per package, times the count.

Money is in agorot so totals are exact.
"""
import math
from dataclasses import dataclass
from functools import reduce
from typing import Dict, List, Optional

from src.optimizer.basket import BasketLine, CountedLine, PackagedLine, WeighedLine
from src.units import GRAM

# Pack sizes are matched to a tenth of a base unit (0.1 g / 0.1 ml).
_RESOLUTION = 10


@dataclass(frozen=True)
class Offer:
    """A product as one chain sells it."""
    barcode: str
    name: str
    price: float
    is_weighted: bool
    unit: str
    pack_size: Optional[float]

    @property
    def price_agorot(self) -> int:
        return round(self.price * 100)


@dataclass
class PlannedItem:
    offer: Offer
    # Packs for packaged and counted lines; kilos for weighed lines.
    quantity: float
    cost_agorot: int


@dataclass
class PurchasePlan:
    items: List[PlannedItem]
    cost_agorot: int
    # Packaged lines only: the total bought and how much more than requested, in base units.
    delivered: Optional[float] = None
    surplus: float = 0.0
    unit: Optional[str] = None

    @property
    def notes(self) -> List[str]:
        if self.surplus and self.delivered is not None and self.unit is not None:
            return [f"{_format_amount(self.delivered, self.unit)} instead of "
                    f"{_format_amount(self.delivered - self.surplus, self.unit)}: no packs add up exactly"]
        return []


def plan_purchase(line: BasketLine, offers: List[Offer]) -> Optional[PurchasePlan]:
    """The cheapest way to buy `line` from `offers`, or None if no offer can serve it."""
    if isinstance(line, WeighedLine):
        return _plan_weighed(line, offers)
    if isinstance(line, PackagedLine):
        return _plan_packaged(line, offers)
    if isinstance(line, CountedLine):
        return _plan_counted(line, offers)
    raise TypeError(f"unknown line {line!r}")


def _plan_weighed(line: WeighedLine, offers: List[Offer]) -> Optional[PurchasePlan]:
    weighed = [o for o in offers if o.is_weighted and o.unit == GRAM and o.pack_size]
    if not weighed:
        return None
    # A weighed offer's price is for pack_size grams (1 kg in the chains' files).
    costs = {o: round(o.price_agorot * line.grams / o.pack_size) for o in weighed}
    best = min(weighed, key=lambda o: (costs[o], o.barcode))
    return PurchasePlan([PlannedItem(best, line.kg, costs[best])], costs[best])


def _plan_counted(line: CountedLine, offers: List[Offer]) -> Optional[PurchasePlan]:
    packages = [o for o in offers if not o.is_weighted]
    if not packages:
        return None
    best = min(packages, key=lambda o: (o.price_agorot, o.barcode))
    cost = best.price_agorot * line.count
    return PurchasePlan([PlannedItem(best, line.count, cost)], cost)


def _plan_packaged(line: PackagedLine, offers: List[Offer]) -> Optional[PurchasePlan]:
    unit, target = line.target
    packs = [o for o in offers if not o.is_weighted and o.unit == unit and o.pack_size]
    if not packs:
        return None

    # Same size, different products: only the cheapest can be part of the best plan.
    by_size: Dict[int, Offer] = {}
    for offer in packs:
        size = round((offer.pack_size or 0) * _RESOLUTION)
        if size not in by_size or (offer.price_agorot, offer.barcode) < (by_size[size].price_agorot, by_size[size].barcode):
            by_size[size] = offer

    # Unbounded knapsack over amounts, in steps of the sizes' common divisor.
    target_steps = round(target * _RESOLUTION)
    step = reduce(math.gcd, [*by_size, target_steps])
    sizes = {size // step: offer for size, offer in by_size.items()}
    goal = target_steps // step
    limit = goal + max(sizes)  # beyond this, dropping a pack still covers the goal

    # best[t]: (cost, packs) of the cheapest way to buy exactly t steps; via[t]: last size added.
    best = [None] * (limit + 1)
    via = [0] * (limit + 1)
    best[0] = (0, 0)
    for t in range(1, limit + 1):
        for size, offer in sizes.items():
            if size <= t and best[t - size] is not None:
                cost, count = best[t - size]
                candidate = (cost + offer.price_agorot, count + 1)
                if best[t] is None or candidate < best[t]:
                    best[t], via[t] = candidate, size

    reachable = next(t for t in range(goal, limit + 1) if best[t] is not None)
    counts: Dict[int, int] = {}
    t = reachable
    while t:
        counts[via[t]] = counts.get(via[t], 0) + 1
        t -= via[t]

    items = [
        PlannedItem(sizes[size], count, sizes[size].price_agorot * count)
        for size, count in sorted(counts.items(), reverse=True)
    ]
    delivered = reachable * step / _RESOLUTION
    return PurchasePlan(items, best[reachable][0], delivered, delivered - target, unit)


def _format_amount(amount: float, unit: str) -> str:
    if unit in ("g", "ml") and amount >= 1000:
        return f"{amount / 1000:g} {'kg' if unit == 'g' else 'L'}"
    return f"{amount:g} {unit}"
