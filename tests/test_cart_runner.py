import copy

import pytest

from src.cart.base import AddressError, remove_products
from src.cart.interact import confirm_address
from src.cart.runner import summarize

LABEL = "כהן יעקב 10, באר שבע"
NOTES = ['Shufersal has no street "כהנ יעקב"; the closest is "כהן יעקב"']


def test_an_inferred_address_is_asked_about_and_used_when_confirmed():
    questions = []

    confirm_address("שופרסל", LABEL, NOTES, lambda q: questions.append(q) or True)

    assert len(questions) == 1 and "כהנ יעקב" in questions[0] and "Deliver to כהן יעקב 10, באר שבע?" in questions[0]


def test_an_inferred_address_the_shopper_declines_stops_the_run():
    with pytest.raises(AddressError, match="wasn't confirmed"):
        confirm_address("שופרסל", LABEL, NOTES, lambda q: False)


def test_an_exact_address_isnt_asked_about():
    confirm_address("שופרסל", "x", [], lambda q: pytest.fail("asked"))


def test_an_address_confirmed_earlier_in_the_run_isnt_asked_again():
    confirm_address("שופרסל", LABEL, NOTES, lambda q: pytest.fail("asked"), confirmed={LABEL})


def product(barcode, cost):
    return {"barcode": barcode, "name": f"name {barcode}", "quantity": 1, "quantity_unit": "packages", "cost": cost}


RESULT = {
    "status": "success",
    "summary": {"chains_used": 1, "delivery_total": 35.9, "groceries_total": 30.0, "grand_total": 65.9,
                "deal_savings": 0},
    "chains": [{
        "chain_id": "7290027600007", "chain_name": "שופרסל", "subtotal": 30.0, "delivery_fee": 35.9,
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
        "address_notes": ['Shufersal has no street "כהנ יעקב"; the closest is "כהן יעקב"'],
        "added": [{"name": "חומוס", "notes": ["the cart charges 21.80, not 19.80"]}],
        "removed": [{"name": "חלב 3%", "reason": "not sold for delivery to this address"}],
        "existing": [{"site_code": "P_99", "name": "קוטג' תנובה 5%", "site_quantity": 3.0, "in_stock": False},
                     {"site_code": "P_60880", "name": "ספגטי", "site_quantity": 2.0, "in_stock": True}],
        "cleared": [],
    }

    lines = messages(result)
    text = "\n".join(lines)

    assert lines[0] == "שופרסל: delivery to כהן יעקב 10, באר שבע."
    assert '! Shufersal has no street "כהנ יעקב"; the closest is "כהן יעקב" (you confirmed it).' in lines[1]
    assert "Your cart already had 2 lines before this run" in text
    assert "קוטג' תנובה 5% x3 (out of stock here: it won't be delivered)" in text
    assert text.count("ספגטי x2") == 1 and "ספגטי x2 (" not in text
    assert ("Added 1 products, ₪21.80 at the site's prices + ₪35.90 delivery = ₪57.70 "
            "(the site may apply more deals at checkout)." in text)
    assert "Removed from the list: חלב 3% (not sold for delivery to this address)" in text
    assert "חומוס: the cart charges 21.80, not 19.80" in text


def test_summary_says_when_delivery_is_free():
    result = copy.deepcopy(RESULT)
    result["chains"][0]["delivery_fee"] = 0
    result["chains"][0]["cart"] = {
        "status": "filled", "address": "x", "site_subtotal": 400.0, "address_notes": [], "added": [], "removed": [],
        "existing": [], "cleared": [],
    }

    assert any("₪400.00 at the site's prices + free delivery = ₪400.00" in m for m in messages(result))


def test_summary_lists_the_lines_clear_cart_removed():
    result = copy.deepcopy(RESULT)
    result["chains"][0]["cart"] = {
        "status": "filled", "address": "x", "site_subtotal": 5.0, "address_notes": [], "added": [], "removed": [],
        "existing": [], "cleared": [{"site_code": "P_99", "name": "קוטג' תנובה 5%", "site_quantity": 3.0}],
    }

    text = "\n".join(messages(result))

    assert "Removed the 1 lines that were in your cart before this run:" in text and "קוטג' תנובה 5% x3" in text
    assert "already had" not in text


def test_summary_passes_on_an_unsupported_chains_message():
    result = copy.deepcopy(RESULT)
    result["chains"][0]["cart"] = {"status": "unsupported", "message": "Filling RamiLevy's cart isn't supported yet"}

    assert messages(result) == ["שופרסל: Filling RamiLevy's cart isn't supported yet"]
