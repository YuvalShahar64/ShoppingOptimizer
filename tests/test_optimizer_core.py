import math

from src.optimizer.core import optimize_basket

STORES = ["rami_levy", "shufersal", "yochananof"]
ITEMS = ["Huggies Size 4", "Chicken Breast 1kg", "Milk 3%"]


def chosen_stores(result):
    return [s["chain_id"] for s in result["stores"]]


def allocation(result):
    return {i["name"]: s["chain_id"] for s in result["stores"] for i in s["items"]}


def test_split_optimal_when_price_gap_exceeds_delivery_fee():
    # Each chain is 40 NIS cheaper on one item, more than the extra 30 NIS fee.
    pricing = {
        "Huggies Size 4": {"rami_levy": 90.0, "shufersal": 50.0, "yochananof": 85.0},
        "Chicken Breast 1kg": {"rami_levy": 35.0, "shufersal": 75.0, "yochananof": 40.0},
        "Milk 3%": {"rami_levy": 6.80, "shufersal": 6.80, "yochananof": 6.80},
    }

    result = optimize_basket(ITEMS, STORES, pricing)

    assert result["status"] == "success"
    assert chosen_stores(result) == ["rami_levy", "shufersal"]
    assert allocation(result) == {
        "Huggies Size 4": "shufersal",
        "Chicken Breast 1kg": "rami_levy",
        "Milk 3%": "rami_levy",
    }
    assert result["summary"]["total_delivery_fee"] == 60.0
    assert result["summary"]["groceries_subtotal"] == 91.80
    assert result["summary"]["grand_total"] == 151.80


def test_tie_chooses_the_first_store():
    # Rami Levy and Shufersal both total 126.80; Rami Levy is listed first.
    pricing = {
        "Huggies Size 4": {"rami_levy": 55.0, "shufersal": 50.0, "yochananof": 54.0},
        "Chicken Breast 1kg": {"rami_levy": 35.0, "shufersal": 40.0, "yochananof": 38.0},
        "Milk 3%": {"rami_levy": 6.80, "shufersal": 6.80, "yochananof": 6.80},
    }

    result = optimize_basket(ITEMS, STORES, pricing)

    assert result["status"] == "success"
    assert chosen_stores(result) == ["rami_levy"]
    assert result["summary"]["total_stores_used"] == 1
    assert result["summary"]["grand_total"] == 126.80


def test_forced_split_due_to_inventory():
    # Only Yochananof has the pasta; Shufersal's Huggies is 40 NIS cheaper there.
    pricing = {
        "Huggies Size 4": {"rami_levy": 60.0, "shufersal": 50.0, "yochananof": 90.0},
        "Chicken Breast 1kg": {"rami_levy": 35.0, "shufersal": 40.0, "yochananof": 40.0},
        "Specialty Gluten Free Pasta": {"rami_levy": math.inf, "shufersal": math.inf, "yochananof": 15.0},
    }
    items = ["Huggies Size 4", "Chicken Breast 1kg", "Specialty Gluten Free Pasta"]

    result = optimize_basket(items, STORES, pricing)

    assert result["status"] == "success"
    assert chosen_stores(result) == ["shufersal", "yochananof"]
    assert allocation(result)["Specialty Gluten Free Pasta"] == "yochananof"
    assert allocation(result)["Huggies Size 4"] == "shufersal"
    assert result["summary"]["grand_total"] == 165.0


def test_unfulfillable_basket_returns_error():
    pricing = {"Caviar": {"rami_levy": math.inf}}

    result = optimize_basket(["Caviar"], STORES, pricing)

    assert result == {"status": "error", "message": "Unfulfillable basket"}


def test_duplicate_items_are_counted_and_listed_consistently():
    pricing = {"Milk 3%": {"rami_levy": 5.0}}

    result = optimize_basket(["Milk 3%", "Milk 3%"], ["rami_levy"], pricing)

    store = result["stores"][0]
    assert store["items"] == [{"name": "Milk 3%", "price": 5.0}] * 2
    assert store["subtotal"] == 10.0
    assert result["summary"]["groceries_subtotal"] == 10.0
    assert result["summary"]["grand_total"] == 40.0


def test_empty_basket_uses_no_stores_and_costs_nothing():
    result = optimize_basket([], STORES, {})

    assert result == {
        "status": "success",
        "summary": {
            "total_stores_used": 0,
            "total_delivery_fee": 0.0,
            "groceries_subtotal": 0.0,
            "grand_total": 0.0,
        },
        "stores": [],
    }


def test_equal_totals_tie_exactly_despite_float_rounding():
    # In floats 0.1 + 0.2 != 0.15 + 0.15, which used to hand the tie to the second store.
    pricing = {
        "Gum": {"rami_levy": 0.10, "shufersal": 0.15},
        "Candy": {"rami_levy": 0.20, "shufersal": 0.15},
    }

    result = optimize_basket(["Gum", "Candy"], ["rami_levy", "shufersal"], pricing, delivery_fee=30.0)

    assert chosen_stores(result) == ["rami_levy"]
    assert result["summary"]["groceries_subtotal"] == 0.30
    assert result["summary"]["grand_total"] == 30.30
