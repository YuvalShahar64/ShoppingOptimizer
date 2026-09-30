import itertools
import math
import json
from typing import List, Dict, Any

def optimize_basket(
    items: List[str],
    available_stores: List[str],
    pricing_matrix: Dict[str, Dict[str, float]],
    delivery_fee: float = 30.0
) -> Dict[str, Any]:
    best_cost = math.inf
    best_split = None
    best_store_combination = tuple()

    for r in range(1, len(available_stores) + 1):
        for store_subset in itertools.combinations(available_stores, r):
            subset_total_cost = len(store_subset) * delivery_fee
            item_allocation = {}
            is_feasible = True

            for item in items:
                min_price = math.inf
                best_store_for_item = None

                for store in store_subset:
                    price = pricing_matrix.get(item, {}).get(store, math.inf)
                    if price < min_price:
                        min_price = price
                        best_store_for_item = store

                if min_price == math.inf:
                    is_feasible = False
                    break

                subset_total_cost += min_price
                item_allocation[item] = {
                    "store": best_store_for_item,
                    "price": min_price
                }

            if is_feasible and subset_total_cost < best_cost:
                best_cost = subset_total_cost
                best_split = item_allocation
                best_store_combination = store_subset

    if best_cost == math.inf:
        return {"status": "error", "message": "Unfulfillable basket"}

    stores_summary = []
    for store in best_store_combination:
        store_items = [
            {"name": k, "price": v["price"]}
            for k, v in best_split.items() if v["store"] == store
        ]
        subtotal = sum(i["price"] for i in store_items)
        stores_summary.append({
            "chain_id": store,
            "delivery_fee": delivery_fee,
            "subtotal": subtotal,
            "items": store_items
        })

    return {
        "status": "success",
        "summary": {
            "total_stores_used": len(best_store_combination),
            "total_delivery_fee": len(best_store_combination) * delivery_fee,
            "groceries_subtotal": best_cost - (len(best_store_combination) * delivery_fee),
            "grand_total": best_cost
        },
        "stores": stores_summary
    }
