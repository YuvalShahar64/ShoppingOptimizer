import pytest
from pydantic import TypeAdapter, ValidationError

from src.optimizer.basket import BasketLine, CountedLine, PackagedLine, WeighedLine
from src.optimizer.purchase import Offer, plan_purchase


def milk(size_ml, price, barcode=None):
    return Offer(barcode or f"milk{size_ml}", f"milk {size_ml} ml", price, False, "ml", size_ml)


def bought(plan):
    """{barcode: quantity} of a plan."""
    return {item.offer.barcode: item.quantity for item in plan.items}


# --- Line format ---------------------------------------------------------------

def test_lines_parse_from_json_by_kind():
    adapter = TypeAdapter(BasketLine)

    assert isinstance(adapter.validate_python({"kind": "weighed", "item": "עגבניה", "category": "c", "kg": 1.5}), WeighedLine)
    assert isinstance(adapter.validate_python(
        {"kind": "packaged", "item": "חלב", "category": "c", "pack_size": 1, "unit": "ליטר", "count": 2}), PackagedLine)
    assert isinstance(adapter.validate_python({"kind": "counted", "item": "ביצים 12", "category": "c", "count": 2}), CountedLine)


@pytest.mark.parametrize("kg", [0.5, 1.0, 1.5, 4.0])
def test_weighed_line_accepts_half_kilo_steps(kg):
    assert WeighedLine(item="tomato", category="c", kg=kg).kg == kg


@pytest.mark.parametrize("kg", [0.7, 1.25, 0.1])
def test_weighed_line_rejects_other_weights(kg):
    with pytest.raises(ValidationError, match="steps of 0.5 kg"):
        WeighedLine(item="tomato", category="c", kg=kg)


def test_packaged_line_rejects_unknown_or_package_units():
    with pytest.raises(ValidationError, match="unknown unit"):
        PackagedLine(item="milk", category="c", pack_size=1, unit="קרטון", count=1)
    with pytest.raises(ValidationError, match="counted lines"):
        PackagedLine(item="eggs", category="c", pack_size=12, unit="יח'", count=1)


def test_counts_must_be_whole_and_positive():
    with pytest.raises(ValidationError):
        CountedLine(item="eggs", category="c", count=0)
    with pytest.raises(ValidationError):
        PackagedLine(item="milk", category="c", pack_size=1, unit="ליטר", count=1.5)


def test_packaged_target_converts_to_base_units():
    assert PackagedLine(item="milk", category="c", pack_size=1.5, unit="ליטר", count=2).target == ("ml", 3000)
    assert PackagedLine(item="cheese", category="c", pack_size=200, unit="גרם", count=3).target == ("g", 600)


# --- Weighed --------------------------------------------------------------------

def test_weighed_cost_is_price_per_kilo_times_kilos():
    tomato = Offer("rami_levy_100", "עגבניה", 4.90, True, "g", 1000)

    plan = plan_purchase(WeighedLine(item="tomato", category="c", kg=1.5), [tomato])

    assert plan.cost_agorot == 735
    assert bought(plan) == {"rami_levy_100": 1.5}


def test_weighed_line_picks_the_cheapest_weighed_product_and_ignores_packs():
    offers = [
        Offer("a", "עגבניה", 6.90, True, "g", 1000),
        Offer("b", "עגבניה שרי", 5.90, True, "g", 1000),
        Offer("c", "עגבניות 500 גרם", 2.00, False, "g", 500),
    ]

    assert bought(plan_purchase(WeighedLine(item="tomato", category="c", kg=1), offers)) == {"b": 1}


def test_weighed_line_with_only_packaged_products_cannot_be_served():
    assert plan_purchase(WeighedLine(item="tomato", category="c", kg=1), [Offer("c", "box", 2.0, False, "g", 500)]) is None


# --- Packaged -------------------------------------------------------------------

def test_requested_pack_size_bought_as_many_times_as_asked():
    plan = plan_purchase(PackagedLine(item="milk", category="c", pack_size=1, unit="ליטר", count=2), [milk(1000, 6.0)])

    assert bought(plan) == {"milk1000": 2}
    assert (plan.cost_agorot, plan.surplus) == (1200, 0)


def test_cheaper_mix_beats_the_requested_pack_size():
    offers = [milk(2000, 12.0), milk(1000, 5.0)]

    plan = plan_purchase(PackagedLine(item="milk", category="c", pack_size=2, unit="ליטר", count=1), offers)

    assert bought(plan) == {"milk1000": 2}
    assert plan.cost_agorot == 1000


def test_requested_size_kept_when_it_is_cheapest():
    offers = [milk(2000, 9.0), milk(1000, 5.0)]

    assert bought(plan_purchase(PackagedLine(item="milk", category="c", pack_size=2, unit="ליטר", count=1), offers)) == {"milk2000": 1}


def test_missing_size_is_made_up_from_other_sizes_exactly():
    offers = [milk(1000, 6.0), milk(500, 3.5), milk(2000, 11.0)]

    plan = plan_purchase(PackagedLine(item="milk", category="c", pack_size=1.5, unit="ליטר", count=1), offers)

    assert bought(plan) == {"milk1000": 1, "milk500": 1}
    assert (plan.cost_agorot, plan.surplus) == (950, 0)


def test_exact_total_beats_a_cheaper_overshoot():
    offers = [milk(1000, 6.0), milk(500, 3.5), milk(2000, 7.0)]

    plan = plan_purchase(PackagedLine(item="milk", category="c", pack_size=1.5, unit="ליטר", count=1), offers)

    assert plan.surplus == 0 and plan.delivered == 1500


def test_smallest_overshoot_when_no_exact_total_exists():
    offers = [milk(1000, 6.0), milk(2000, 10.0)]

    plan = plan_purchase(PackagedLine(item="milk", category="c", pack_size=1.5, unit="ליטר", count=1), offers)

    assert plan.delivered == 2000 and plan.surplus == 500
    assert plan.cost_agorot == 1000  # one 2 L carton beats two 1 L cartons for the same 2 L
    assert plan.notes == ["2 L instead of 1.5 L: no packs add up exactly"]


def test_grams_and_kilos_mix_but_other_dimensions_never_do():
    offers = [
        Offer("cheese200", "גבינה 200 גרם", 8.0, False, "g", 200),
        Offer("cheese1kg", "גבינה 1 ק\"ג", 30.0, False, "g", 1000),
        Offer("drink", "משקה 1 ליטר", 1.0, False, "ml", 1000),
    ]

    plan = plan_purchase(PackagedLine(item="cheese", category="c", pack_size=1.2, unit='ק"ג', count=1), offers)

    assert bought(plan) == {"cheese1kg": 1, "cheese200": 1}


def test_same_size_products_use_the_cheapest():
    offers = [milk(1000, 6.0, "tnuva"), milk(1000, 5.5, "tara")]

    assert bought(plan_purchase(PackagedLine(item="milk", category="c", pack_size=1, unit="ליטר", count=3), offers)) == {"tara": 3}


def test_odd_pack_sizes_are_combined_correctly():
    # 340 g and 500 g packs: 1180 g = 2 x 340 + 1 x 500 exactly.
    offers = [Offer("s340", "340 g", 4.0, False, "g", 340), Offer("s500", "500 g", 5.0, False, "g", 500)]

    plan = plan_purchase(PackagedLine(item="x", category="c", pack_size=1180, unit="גרם", count=1), offers)

    assert bought(plan) == {"s340": 2, "s500": 1} and plan.surplus == 0


def test_packaged_line_without_matching_packs_cannot_be_served():
    weighed = Offer("w", "by weight", 4.0, True, "g", 1000)
    unsized = Offer("u", "no size", 4.0, False, "", None)

    assert plan_purchase(PackagedLine(item="x", category="c", pack_size=1, unit='ק"ג', count=1), [weighed, unsized]) is None


# --- Counted --------------------------------------------------------------------

def test_counted_line_buys_packages_of_the_cheapest_product():
    offers = [Offer("eggs_l", "ביצים 12 L", 14.20, False, "unit", 1), Offer("eggs_m", "ביצים 12 M", 13.10, False, "unit", 1)]

    plan = plan_purchase(CountedLine(item="eggs 12", category="c", count=2), offers)

    assert bought(plan) == {"eggs_m": 2}
    assert plan.cost_agorot == 2620


def test_counted_line_accepts_unsized_packages_but_not_weighed_items():
    unsized = Offer("u", "no size", 3.0, False, "", None)
    weighed = Offer("w", "by weight", 1.0, True, "g", 1000)

    assert bought(plan_purchase(CountedLine(item="x", category="c", count=1), [unsized, weighed])) == {"u": 1}
    assert plan_purchase(CountedLine(item="x", category="c", count=1), [weighed]) is None


def test_no_offers_cannot_be_served():
    assert plan_purchase(CountedLine(item="x", category="c", count=1), []) is None


def test_lines_name_a_brand_only_when_given():
    assert WeighedLine(item="tomato", category="c", kg=1).brand is None
    assert PackagedLine(item="milk", category="c", pack_size=1, unit="ליטר", count=1, brand="תנובה").brand == "תנובה"
    with pytest.raises(ValidationError):
        CountedLine(item="eggs", category="c", count=1, brand="")
