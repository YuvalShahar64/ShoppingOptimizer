import itertools
import math
from typing import List, Dict, Any, Optional, Tuple

from src.config import settings


def _to_agorot(nis: float) -> float:
    # Money is summed as whole agorot so totals are exact and ties compare equal.
    # Missing items stay at infinity.
    return nis if math.isinf(nis) else round(nis * 100)


def _to_nis(agorot: int) -> float:
    return agorot / 100


def optimize_basket(
    items: List[str],
    available_stores: List[str],
    pricing_matrix: Dict[str, Dict[str, float]],
    delivery_fee: Optional[float] = None
) -> Dict[str, Any]:
    if delivery_fee is None:
        delivery_fee = settings.optimizer.default_delivery_fee
    fee = round(delivery_fee * 100)

    # An empty basket needs no store and no delivery.
    if not items:
        return _success_response([], (), fee)

    best_cost = math.inf
    best_allocation: Optional[List[Tuple[str, str, int]]] = None
    best_store_combination: Tuple[str, ...] = tuple()

    for r in range(1, len(available_stores) + 1):
        for store_subset in itertools.combinations(available_stores, r):
            subset_total_cost = len(store_subset) * fee
            # A list, not a dict, so an item listed twice is bought and shown twice.
            item_allocation = []
            is_feasible = True

            for item in items:
                min_price = math.inf
                best_store_for_item = None

                for store in store_subset:
                    price = _to_agorot(pricing_matrix.get(item, {}).get(store, math.inf))
                    if price < min_price:
                        min_price = price
                        best_store_for_item = store

                if min_price == math.inf:
                    is_feasible = False
                    break

                subset_total_cost += min_price
                item_allocation.append((item, best_store_for_item, min_price))

            if is_feasible and subset_total_cost < best_cost:
                best_cost = subset_total_cost
                best_allocation = item_allocation
                best_store_combination = store_subset

    if best_allocation is None:
        return {"status": "error", "message": "Unfulfillable basket"}

    return _success_response(best_allocation, best_store_combination, fee)


def _success_response(
    allocation: List[Tuple[str, str, int]],
    store_combination: Tuple[str, ...],
    fee: int,
) -> Dict[str, Any]:
    stores_summary = []
    for store in store_combination:
        store_items = [(name, price) for name, s, price in allocation if s == store]
        stores_summary.append({
            "chain_id": store,
            "delivery_fee": _to_nis(fee),
            "subtotal": _to_nis(sum(price for _, price in store_items)),
            "items": [{"name": name, "price": _to_nis(price)} for name, price in store_items]
        })

    groceries = sum(price for _, _, price in allocation)
    delivery = len(store_combination) * fee

    return {
        "status": "success",
        "summary": {
            "total_stores_used": len(store_combination),
            "total_delivery_fee": _to_nis(delivery),
            "groceries_subtotal": _to_nis(groceries),
            "grand_total": _to_nis(groceries + delivery)
        },
        "stores": stores_summary
    }
