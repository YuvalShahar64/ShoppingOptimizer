"""
Chooses which chain buys each shopping-list line so the whole basket, delivery
included, costs as little as possible.

Each chain's delivery terms (src/config.py: optimizer.delivery) make this more
than "buy every line where it's cheapest": a chain costs its delivery fee once
if used, the fee is waived when the chain's subtotal reaches its free-delivery
threshold, and a used chain must reach its minimum order. So paying a little
more for a line can pay off by reaching a threshold or avoiding a second fee.

It is solved exactly as a mixed-integer linear program (scipy / HiGHS):
    x[l, c] = 1 if line l is bought at chain c
    u[c]    = 1 if chain c is used
    f[c]    = 1 if chain c's delivery is free
    minimize  sum cost[l, c] * x[l, c] + sum fee[c] * (u[c] - f[c])
    subject to
        every line is bought at exactly one chain   sum_c x[l, c] = 1
        only at used chains                          x[l, c] <= u[c]
        minimum order                                subtotal[c] >= min_order[c] * u[c]
        free delivery only above the threshold       subtotal[c] >= threshold[c] * f[c],  f[c] <= u[c]
Money is in agorot. Ties are broken toward chains listed first, so results are
deterministic.

cost[l, c] already includes the chain's deals on line l (src/optimizer/purchase.py).
Deals are applied per line: a deal that needs units from two lines is not
combined, so a total can come out slightly high, never low. A deal with a use
limit counted in two lines at the same chain is reported in the warnings.
"""
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp

from src.chains import LABELS_BY_CHAIN_ID
from src.config import settings
from src.optimizer.offers import OfferTable


@dataclass(frozen=True)
class DeliveryRules:
    fee: int
    free_threshold: Optional[int] = None
    min_order: Optional[int] = None


@dataclass
class Solution:
    # line index -> chain_id
    assignment: Dict[int, str]
    # chain_id -> delivery paid (0 when free)
    delivery: Dict[str, int]
    groceries: int

    @property
    def total(self) -> int:
        return self.groceries + sum(self.delivery.values())


def delivery_rules(chain_ids: List[str]) -> Dict[str, DeliveryRules]:
    """The configured delivery terms of each chain, in agorot."""
    rules = {}
    for chain_id in chain_ids:
        terms = settings.optimizer.delivery[LABELS_BY_CHAIN_ID[chain_id]]
        fee = terms.member_fee if terms.club_member and terms.member_fee is not None else terms.fee
        rules[chain_id] = DeliveryRules(
            fee=_agorot(fee),
            free_threshold=None if terms.free_delivery_threshold is None else _agorot(terms.free_delivery_threshold),
            min_order=None if terms.min_order is None else _agorot(terms.min_order),
        )
    return rules


def solve(costs: List[Dict[str, int]], rules: Dict[str, DeliveryRules], chains: List[str]) -> Optional[Solution]:
    """
    costs[l][c]: the cost in agorot of buying line l at chain c (absent if c
    can't serve l). `chains` lists the chains in tie-break order. Returns the
    cheapest Solution, or None if no assignment satisfies the minimum orders.
    """
    if not costs:
        return Solution({}, {}, 0)
    rank = {c: i + 1 for i, c in enumerate(chains)}
    x = [(l, c) for l, line in enumerate(costs) for c in chains if c in line]
    free = [c for c in chains if rules[c].free_threshold is not None]
    n_x, n_u = len(x), len(chains)
    u_index = {c: n_x + i for i, c in enumerate(chains)}
    f_index = {c: n_x + n_u + i for i, c in enumerate(free)}
    n = n_x + n_u + len(free)

    # Money first, then the tie-break: the objective is money * scale + preference,
    # with scale larger than any possible preference total.
    preference = np.zeros(n)
    money = np.zeros(n)
    for i, (l, c) in enumerate(x):
        money[i] = costs[l][c]
        preference[i] = rank[c]
    for c in chains:
        money[u_index[c]] = rules[c].fee
        preference[u_index[c]] = rank[c]
    for c in free:
        money[f_index[c]] = -rules[c].fee
    scale = preference.sum() + 1
    objective = money * scale + preference

    rows, lower, upper = [], [], []

    def constrain(coefficients: Dict[int, float], lo: float, hi: float) -> None:
        row = np.zeros(n)
        for index, value in coefficients.items():
            row[index] = value
        rows.append(row)
        lower.append(lo)
        upper.append(hi)

    for l in range(len(costs)):
        constrain({i: 1 for i, (line, _) in enumerate(x) if line == l}, 1, 1)
    for i, (_, c) in enumerate(x):
        constrain({i: 1, u_index[c]: -1}, -np.inf, 0)
    for c in chains:
        subtotal = {i: costs[l][chain] for i, (l, chain) in enumerate(x) if chain == c}
        min_order, threshold = rules[c].min_order, rules[c].free_threshold
        if min_order:
            constrain({**subtotal, u_index[c]: -min_order}, 0, np.inf)
        if threshold is not None:
            constrain({**subtotal, f_index[c]: -threshold}, 0, np.inf)
            constrain({f_index[c]: 1, u_index[c]: -1}, -np.inf, 0)

    result = milp(
        objective,
        constraints=LinearConstraint(np.array(rows), np.array(lower), np.array(upper)),
        integrality=np.ones(n),
        bounds=Bounds(0, 1),
        options={"mip_rel_gap": 0},
    )
    if result.status != 0:
        return None

    chosen = np.round(result.x).astype(int)
    assignment = {l: c for i, (l, c) in enumerate(x) if chosen[i]}
    groceries = sum(costs[l][c] for l, c in assignment.items())
    delivery = {}
    for c in chains:
        if chosen[u_index[c]]:
            delivery[c] = 0 if c in f_index and chosen[f_index[c]] else rules[c].fee
    return Solution(assignment, delivery, groceries)


def optimize(table: OfferTable, rules: Optional[Dict[str, DeliveryRules]] = None) -> Dict[str, Any]:
    """The cheapest basket for an OfferTable, as a JSON-ready dict."""
    chains = [c.chain_id for c in table.chains if c.is_fresh]
    rules = rules or delivery_rules(chains)
    costs = [{c: plan.cost_agorot for c, plan in lo.plans.items()} for lo in table.lines]
    unavailable = [
        {"item": u.line.item, "reason": u.reason, "message": u.message} for u in table.unavailable
    ]
    base = {"unavailable_items": unavailable, "warnings": table.warnings}

    if not table.lines:
        return {"status": "error", "message": "Nothing on the list can be bought", **base}
    solution = solve(costs, rules, chains)
    if solution is None:
        return {"status": "error", "message": "No combination of chains meets their minimum orders", **base}

    by_chain = {c.chain_id: c for c in table.chains}
    chain_results = []
    savings = 0
    warnings = list(table.warnings)
    for chain_id, fee in solution.delivery.items():
        lines = [(l, table.lines[l]) for l, c in sorted(solution.assignment.items()) if c == chain_id]
        subtotal = sum(lo.plans[chain_id].cost_agorot for _, lo in lines)
        chain_savings = sum(lo.plans[chain_id].saving_agorot for _, lo in lines)
        savings += chain_savings
        warnings += _shared_limited_deals(by_chain[chain_id].chain_name, [lo.plans[chain_id] for _, lo in lines])
        chain_results.append({
            "chain_id": chain_id,
            "chain_name": by_chain[chain_id].chain_name,
            "branch_name": by_chain[chain_id].branch_name,
            "prices_date": by_chain[chain_id].snapshot_date,
            "delivery_fee": _nis(fee),
            "free_delivery": fee == 0,
            "subtotal": _nis(subtotal),
            "deal_savings": _nis(chain_savings),
            "items": [_line_result(lo, lo.plans[chain_id]) for _, lo in lines],
        })

    return {
        "status": "partial" if unavailable else "success",
        "summary": {
            "chains_used": len(solution.delivery),
            "delivery_total": _nis(sum(solution.delivery.values())),
            "groceries_total": _nis(solution.groceries),
            "grand_total": _nis(solution.total),
            "deal_savings": _nis(savings),
        },
        "chains": chain_results,
        **{**base, "warnings": warnings},
    }


def _shared_limited_deals(chain_name: str, plans) -> List[str]:
    """Deals with a use limit that more than one line counted on."""
    lines_using: Dict[str, set] = {}
    deals = {}
    for index, plan in enumerate(plans):
        for item in plan.items:
            if item.deal is not None and item.deal.max_uses is not None:
                lines_using.setdefault(item.deal.promotion_id, set()).add(index)
                deals[item.deal.promotion_id] = item.deal
    return [
        f"{chain_name}: the deal \"{deals[pid].description}\" is limited to {deals[pid].max_uses} per order "
        f"and was counted on {len(used)} lines; the total may be slightly low"
        for pid, used in lines_using.items() if len(used) > 1
    ]


def _line_result(line_offers, plan) -> Dict[str, Any]:
    return {
        "item": line_offers.line.item,
        "cost": _nis(plan.cost_agorot),
        "products": [_product_result(i) for i in plan.items],
        "notes": plan.notes,
    }


def _product_result(item) -> Dict[str, Any]:
    offer = item.offer
    weighed = offer.is_weighted
    result = {
        "barcode": offer.barcode,
        "name": offer.name,
        "quantity": item.quantity,
        "quantity_unit": "kg" if weighed else "packages",
        # The regular shelf price: per kg for weighed products (priced per pack_size grams), else per package.
        "unit_price": round(offer.price * 1000 / offer.pack_size, 2) if weighed else offer.price,
        "cost": _nis(item.cost_agorot),
    }
    if item.deal is not None:
        result["deal"] = {"description": item.deal.description, "saving": _nis(item.saving_agorot)}
        if item.deal.max_uses is not None:
            result["deal"]["limit_per_order"] = item.deal.max_uses
    return result


def _agorot(nis: float) -> int:
    return round(nis * 100)


def _nis(agorot: int) -> float:
    return agorot / 100
