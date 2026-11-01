import copy

from src.cart.base import remove_products
from src.cart.runner import summarize


def product(barcode, cost):
    return {"barcode": barcode, "name": f"name {barcode}", "quantity": 1, "quantity_unit": "packages", "cost": cost}


RESULT = {
    "status": "success",
    "summary": {"chains_used": 1, "delivery_total": 35.9, "groceries_total": 30.0, "grand_total": 65.9,
                "deal_savings": 0},
    "chains": [{
        "chain_id": "7290027600007", "chain_name": "שופרסל", "subtotal": 30.0,
        "items": [
            {"item": "חלב", "cost": 6.0, "products": [product("milk", 6.0)]},
            {"item": "פסטה", "cost": 24.0, "products": [product("spaghetti", 13.0), product("penne", 11.0)]},
        ],
    }],
    "unavailable_items": [],
    "warnings": [],
}


def test_removing_products_updates_the_chain_and_the_totals():
    result = copy.deepcopy(RESULT)
    chain = result["chains"][0]

    remove_products(result, chain, ["milk", "penne"])

    assert [(i["item"], i["cost"], [p["barcode"] for p in i["products"]]) for i in chain["items"]] == [
        ("פסטה", 13.0, ["spaghetti"])]
    assert chain["subtotal"] == 13.0
    assert result["summary"]["groceries_total"] == 13.0 and result["summary"]["grand_total"] == 48.9
    assert result["unavailable_items"] == [{"item": "חלב", "reason": "not_in_stock",
                                            "message": "שופרסל can't deliver it to this address"}]
    assert result["status"] == "partial"


def test_removing_nothing_changes_nothing():
    result = copy.deepcopy(RESULT)

    remove_products(result, result["chains"][0], [])

    assert result == RESULT


def messages(result):
    out = []
    summarize(result, out.append)
    return out


def test_summary_names_the_address_removed_products_notes_and_existing_lines():
    result = copy.deepcopy(RESULT)
    result["chains"][0]["cart"] = {
        "status": "filled", "address": "כהן יעקב 10, באר שבע", "site_subtotal": 21.8,
        "added": [{"name": "חומוס", "notes": ["the cart charges 21.80, not 19.80"]}],
        "removed": [{"name": "חלב 3%", "reason": "not sold for delivery to this address"}],
        "existing": [{"site_code": "P_99", "name": "קוטג'"}],
    }

    text = "\n".join(messages(result))

    assert "1 products in your cart for delivery to כהן יעקב 10, באר שבע, ₪21.80" in text
    assert "Removed from the list: חלב 3% (not sold for delivery to this address)" in text
    assert "חומוס: the cart charges 21.80, not 19.80" in text
    assert "Already in your cart before this run, left as is: קוטג'" in text


def test_summary_passes_on_an_unsupported_chains_message():
    result = copy.deepcopy(RESULT)
    result["chains"][0]["cart"] = {"status": "unsupported", "message": "Filling RamiLevy's cart isn't supported yet"}

    assert messages(result) == ["שופרסל: Filling RamiLevy's cart isn't supported yet"]
