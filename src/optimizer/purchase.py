"""
How much to buy: for one shopping-list line and one chain's matching products
(offers), the cheapest way to buy what the line asks for, the chain's deals
included.

- weighed line:  the cheapest weighed product, price per kg x kilos.
- packaged line: the cheapest combination of pack sizes that adds up to the
                 requested total exactly (e.g. 2 L as 1 x 2 L, 2 x 1 L or
                 1 x 1.5 L + 1 x 0.5 L). If no combination is exact, the
                 smallest total above it, and the plan says by how much.
- counted line:  the cheapest combination of packages adding up to the count.

Deals (Offer.deals, from the chain's promotions) are applied within the line:
- bundle "q for P": q packs of any of the deal's products for P
  (on a weighed product, a bundle of 1 is a price per kg);
- buy_x_get_y "2+1": of every q packs of a product, only paid_qty are paid for;
- percent_off: rate % off q = min_qty packs of a product (off every kilo, for weighed);
- weighed_price: a price per kg from min_qty kg.
Each unit gets at most one deal (no stacking), a deal is used only where it is
cheaper than the regular price, and never more often than its max_uses. A
packaged or counted line never buys more to reach a deal: the exact amount (or
the smallest amount above it) comes first, deals only make it cheaper.

Money is in agorot so totals are exact.
"""
import itertools
import math
from dataclasses import dataclass, field
from functools import reduce
from typing import Dict, List, Optional, Tuple

from src.optimizer.basket import BasketLine, CountedLine, PackagedLine, WeighedLine
from src.units import GRAM

# Pack sizes are matched to a tenth of a base unit (0.1 g / 0.1 ml).
_RESOLUTION = 10
# Combinations of limited deals tried per line; beyond it, the smallest savings are dropped.
_MAX_LIMITED_COMBINATIONS = 4096


@dataclass(frozen=True)
class Deal:
    """A supported chain promotion (see PromotionModel); prices in NIS."""
    promotion_id: str
    description: str
    kind: str
    min_qty: float
    discounted_price: Optional[float] = None
    discount_rate: Optional[float] = None
    paid_qty: Optional[int] = None
    max_uses: Optional[int] = None


@dataclass(frozen=True)
class Offer:
    """A product as one chain sells it, with the deals it is part of there."""
    barcode: str
    name: str
    price: float
    is_weighted: bool
    unit: str
    pack_size: Optional[float]
    deals: Tuple[Deal, ...] = ()

    @property
    def price_agorot(self) -> int:
        return round(self.price * 100)


@dataclass
class PlannedItem:
    offer: Offer
    # Packs for packaged and counted lines; kilos for weighed lines.
    quantity: float
    cost_agorot: int
    deal: Optional[Deal] = None
    # What the deal saved on these units, against the regular price.
    saving_agorot: int = 0


@dataclass
class PurchasePlan:
    items: List[PlannedItem]
    cost_agorot: int
    # Packaged lines only: the total bought and how much more than requested, in base units.
    delivered: Optional[float] = None
    surplus: float = 0.0
    unit: Optional[str] = None

    @property
    def saving_agorot(self) -> int:
        return sum(i.saving_agorot for i in self.items)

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
        unit, target = line.target
        packs = [o for o in offers if not o.is_weighted and o.unit == unit and o.pack_size]
        if not packs:
            return None
        plan, steps_bought, step = _plan_packs(packs, lambda o: round(o.pack_size * _RESOLUTION),
                                               round(target * _RESOLUTION))
        delivered = steps_bought * step / _RESOLUTION
        plan.delivered, plan.surplus, plan.unit = delivered, delivered - target, unit
        return plan
    if isinstance(line, CountedLine):
        packages = [o for o in offers if not o.is_weighted]
        if not packages:
            return None
        return _plan_packs(packages, lambda o: 1, line.count)[0]
    raise TypeError(f"unknown line {line!r}")


# --- Weighed --------------------------------------------------------------------

def _plan_weighed(line: WeighedLine, offers: List[Offer]) -> Optional[PurchasePlan]:
    weighed = [o for o in offers if o.is_weighted and o.unit == GRAM and o.pack_size]
    if not weighed:
        return None
    plans = [_weighed_item(o, line.kg) for o in weighed]
    best = min(plans, key=lambda i: (i.cost_agorot, i.offer.barcode))
    return PurchasePlan([best], best.cost_agorot)


def _weighed_item(offer: Offer, kg: float) -> PlannedItem:
    # A weighed offer's price is for pack_size grams (1 kg in the chains' files).
    per_kg = offer.price_agorot * 1000 / offer.pack_size
    regular = round(per_kg * kg)
    best = PlannedItem(offer, kg, regular)
    for deal in offer.deals:
        if deal.kind == "bundle":
            # A sale price of a weighed product is per kg; "2 for 30" has no meaning by weight.
            if deal.min_qty != 1 or deal.discounted_price is None:
                continue
            deal_per_kg = deal.discounted_price * 100
        elif kg < deal.min_qty:
            continue
        elif deal.kind == "weighed_price" and deal.discounted_price is not None:
            deal_per_kg = deal.discounted_price * 100
        elif deal.kind == "percent_off" and deal.discount_rate:
            deal_per_kg = per_kg * (1 - deal.discount_rate / 100)
        else:
            continue
        discounted_kg = kg if deal.max_uses is None else min(kg, deal.max_uses * deal.min_qty)
        cost = round(deal_per_kg * discounted_kg + per_kg * (kg - discounted_kg))
        if cost < best.cost_agorot:
            best = PlannedItem(offer, kg, cost, deal, regular - cost)
    return best


# --- Packaged and counted -----------------------------------------------------------

@dataclass(frozen=True)
class _Choice:
    """A way to add packs to the basket: one pack at its price, or a deal's packs at the deal's price."""
    steps: int
    cost: int
    offer: Offer
    packs: int
    deal: Optional[Deal] = None

    @property
    def saving(self) -> int:
        return self.offer.price_agorot * self.packs - self.cost


def _plan_packs(offers: List[Offer], size_of, target: int) -> Tuple[PurchasePlan, int, int]:
    """
    The cheapest packs adding up to `target` exactly, or else to the smallest
    total above it. `size_of(offer)` is a pack's amount in the target's units.
    Returns the plan, the total bought (in steps) and the step size.
    """
    step = reduce(math.gcd, [*(size_of(o) for o in offers), target])
    regular, unlimited, limited = _choices(offers, lambda o: size_of(o) // step)
    goal = target // step
    free = regular + unlimited
    limit = goal + max(c.steps for c in free + limited)  # beyond this, dropping a choice still covers the goal

    # Unbounded knapsack over the choices usable any number of times.
    # best[t]: (cost, packs) of the cheapest way to buy exactly t steps; via[t]: the last choice added.
    best: List[Optional[Tuple[int, int]]] = [None] * (limit + 1)
    via = [0] * (limit + 1)
    best[0] = (0, 0)
    for t in range(1, limit + 1):
        for index, choice in enumerate(free):
            if choice.steps <= t and best[t - choice.steps] is not None:
                cost, packs = best[t - choice.steps]
                candidate = (cost + choice.cost, packs + choice.packs)
                if best[t] is None or candidate < best[t]:
                    best[t], via[t] = candidate, index

    # Deals with a use limit: try every number of uses of each, filling the rest from the knapsack.
    limited = _fit_combinations(limited, goal)
    winner = None
    for uses in itertools.product(*(range(_max_uses(c, goal) + 1) for c in limited)):
        steps = sum(n * c.steps for n, c in zip(uses, limited))
        cost = sum(n * c.cost for n, c in zip(uses, limited))
        packs = sum(n * c.packs for n, c in zip(uses, limited))
        rest = next((t for t in range(max(goal - steps, 0), limit + 1) if best[t] is not None), None)
        if rest is None:
            continue
        candidate = (steps + rest, cost + best[rest][0], packs + best[rest][1], uses, rest)
        if winner is None or candidate[:3] < winner[:3]:
            winner = candidate

    total, cost, _, uses, rest = winner
    picked: Dict[_Choice, int] = {c: n for c, n in zip(limited, uses) if n}
    t = rest
    while t:
        choice = free[via[t]]
        picked[choice] = picked.get(choice, 0) + 1
        t -= choice.steps
    return PurchasePlan(_planned_items(picked), cost), total, step


def _choices(offers: List[Offer], steps_of) -> Tuple[List[_Choice], List[_Choice], List[_Choice]]:
    """(single packs, unlimited deals, deals with a use limit) for the offers."""
    # Same size, different products: only the cheapest single pack can be part of the best plan.
    regular: Dict[int, _Choice] = {}
    for offer in offers:
        choice = _Choice(steps_of(offer), offer.price_agorot, offer, 1)
        current = regular.get(choice.steps)
        if current is None or (choice.cost, offer.barcode) < (current.cost, current.offer.barcode):
            regular[choice.steps] = choice

    # A deal's choices: per pack size for a bundle (any of its products, same price),
    # per product otherwise. Only those cheaper than the regular price.
    by_deal: Dict[str, Dict[tuple, _Choice]] = {}
    for offer in sorted(offers, key=lambda o: (o.price_agorot, o.barcode)):
        for deal in offer.deals:
            choice = _deal_choice(deal, offer, steps_of(offer))
            if choice is None or choice.cost >= offer.price_agorot * choice.packs:
                continue
            key = (choice.steps,) if deal.kind == "bundle" else (choice.steps, offer.barcode)
            by_deal.setdefault(deal.promotion_id, {}).setdefault(key, choice)

    unlimited, limited = [], []
    for choices in by_deal.values():
        options = list(choices.values())
        if options[0].deal.max_uses is None:
            unlimited.extend(options)
        else:
            # The limit is for the whole deal: keep its single best choice (lowest cost per step).
            limited.append(min(options, key=lambda c: (c.cost / c.steps, c.offer.barcode)))
    return list(regular.values()), unlimited, limited


def _deal_choice(deal: Deal, offer: Offer, steps: int) -> Optional[_Choice]:
    packs = deal.min_qty
    if packs != int(packs):
        return None
    packs = int(packs)
    if deal.kind == "bundle" and deal.discounted_price is not None:
        cost = round(deal.discounted_price * 100)
    elif deal.kind == "buy_x_get_y" and deal.paid_qty is not None:
        cost = offer.price_agorot * deal.paid_qty
    elif deal.kind == "percent_off" and deal.discount_rate:
        cost = round(offer.price_agorot * packs * (1 - deal.discount_rate / 100))
    else:
        return None
    return _Choice(steps * packs, cost, offer, packs, deal)


def _max_uses(choice: _Choice, goal: int) -> int:
    # More uses than it takes to cover the goal on their own are never needed.
    return min(choice.deal.max_uses, math.ceil(goal / choice.steps))


def _fit_combinations(limited: List[_Choice], goal: int) -> List[_Choice]:
    limited = sorted(limited, key=lambda c: (-c.saving, c.offer.barcode))
    while math.prod(_max_uses(c, goal) + 1 for c in limited) > _MAX_LIMITED_COMBINATIONS:
        limited.pop()
    return limited


def _planned_items(picked: Dict[_Choice, int]) -> List[PlannedItem]:
    merged: Dict[tuple, PlannedItem] = {}
    for choice, times in picked.items():
        key = (choice.offer.barcode, choice.deal.promotion_id if choice.deal else None)
        item = merged.setdefault(key, PlannedItem(choice.offer, 0, 0, choice.deal))
        item.quantity += choice.packs * times
        item.cost_agorot += choice.cost * times
        item.saving_agorot += choice.saving * times
    return sorted(merged.values(), key=lambda i: (-(i.offer.pack_size or 0), i.offer.barcode, i.deal is None))


def _format_amount(amount: float, unit: str) -> str:
    if unit in ("g", "ml") and amount >= 1000:
        return f"{amount / 1000:g} {'kg' if unit == 'g' else 'L'}"
    return f"{amount:g} {unit}"
