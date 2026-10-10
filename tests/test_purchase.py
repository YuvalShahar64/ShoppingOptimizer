import pytest
from pydantic import TypeAdapter, ValidationError

from src.optimizer.basket import BasketLine, CountedLine, PackagedLine, WeighedLine
from src.optimizer.purchase import Deal, Offer, plan_purchase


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


# --- Deals ----------------------------------------------------------------------

def deal(kind="bundle", min_qty=2, price=None, rate=None, paid=None, max_uses=None, pid="p1"):
    return Deal(pid, f"deal {pid}", kind, min_qty, price, rate, paid, max_uses)


def soap(price=10.0, barcode="soap", deals=()):
    return Offer(barcode, f"soap {barcode}", price, False, "unit", 1, tuple(deals))


def lines_of(plan):
    """[(barcode, quantity, deal id or None)] of a plan."""
    return sorted((i.offer.barcode, i.quantity, i.deal.promotion_id if i.deal else None) for i in plan.items)


def eggs(count):
    return CountedLine(item="x", category="c", count=count)


def test_bundle_is_used_as_many_times_as_it_fits_and_the_rest_is_regular():
    plan = plan_purchase(eggs(5), [soap(deals=[deal(price=15.0)])])

    assert lines_of(plan) == [("soap", 1, None), ("soap", 4, "p1")]
    assert (plan.cost_agorot, plan.saving_agorot) == (4000, 1000)


def test_deal_is_not_reached_by_buying_more_than_asked():
    # "3 for 20" would be cheaper than 2 x 10, but the line asks for 2.
    plan = plan_purchase(eggs(2), [soap(deals=[deal(min_qty=3, price=20.0)])])

    assert lines_of(plan) == [("soap", 2, None)] and plan.cost_agorot == 2000


def test_deal_dearer_than_the_regular_price_is_ignored():
    plan = plan_purchase(eggs(2), [soap(deals=[deal(price=25.0)])])

    assert lines_of(plan) == [("soap", 2, None)] and plan.saving_agorot == 0


def test_deal_can_make_a_dearer_product_the_cheapest():
    offers = [soap(9.0, "cheap"), soap(12.0, "brand", [deal(price=15.0)])]

    assert lines_of(plan_purchase(eggs(2), offers)) == [("brand", 2, "p1")]


def test_bundle_mixes_products_of_the_same_deal():
    # One "2 for 15" deal on both soaps; 3 units: the deal covers 2, the cheaper regular soap the third.
    shared = deal(price=15.0)
    offers = [soap(9.0, "a", [shared]), soap(12.0, "b", [shared])]

    plan = plan_purchase(eggs(3), offers)

    assert plan.cost_agorot == 2400 and len([i for i in plan.items if i.deal]) == 1


def test_buy_x_get_y_pays_only_for_paid_units():
    plan = plan_purchase(eggs(6), [soap(deals=[deal("buy_x_get_y", min_qty=3, paid=2)])])

    assert lines_of(plan) == [("soap", 6, "p1")]
    assert (plan.cost_agorot, plan.saving_agorot) == (4000, 2000)


def test_percent_off_from_one_unit_discounts_every_unit():
    plan = plan_purchase(eggs(3), [soap(deals=[deal("percent_off", min_qty=1, rate=25)])])

    assert plan.cost_agorot == 2250


def test_percent_off_needs_its_minimum_quantity():
    offers = [soap(deals=[deal("percent_off", min_qty=3, rate=50)])]

    assert plan_purchase(eggs(2), offers).cost_agorot == 2000
    assert plan_purchase(eggs(4), offers).cost_agorot == 2500  # 3 at half price, 1 regular


def test_use_limit_is_respected():
    plan = plan_purchase(eggs(6), [soap(deals=[deal(price=15.0, max_uses=1)])])

    assert lines_of(plan) == [("soap", 2, "p1"), ("soap", 4, None)]
    assert plan.cost_agorot == 5500


def test_use_limit_covers_the_whole_deal_not_each_product():
    shared = deal(price=15.0, max_uses=1)
    offers = [soap(10.0, "a", [shared]), soap(10.0, "b", [shared])]

    assert plan_purchase(eggs(4), offers).cost_agorot == 3500


def test_no_stacking_each_unit_gets_one_deal():
    # Two deals on the same soap: the planner picks per unit, never both on one unit.
    offers = [soap(deals=[deal(price=15.0, pid="pair"), deal("percent_off", min_qty=1, rate=20, pid="pct")])]

    plan = plan_purchase(eggs(3), offers)

    assert plan.cost_agorot == 2300  # 2 for 15 + 1 at 8; stacking would give less
    assert sum(i.quantity for i in plan.items) == 3


def test_deals_apply_to_packaged_lines_by_pack():
    offers = [Offer("m1", "milk 1 L", 7.0, False, "ml", 1000, (deal(price=12.0),)), milk(2000, 13.0)]

    plan = plan_purchase(PackagedLine(item="milk", category="c", pack_size=2, unit="ליטר", count=1), offers)

    assert lines_of(plan) == [("m1", 2, "p1")] and plan.surplus == 0


def test_weighed_sale_price_is_per_kilo():
    tomato = Offer("t", "עגבניה", 6.0, True, "g", 1000, (deal(min_qty=1, price=4.0),))

    plan = plan_purchase(WeighedLine(item="tomato", category="c", kg=1.5), [tomato])

    assert (plan.cost_agorot, plan.saving_agorot) == (600, 300)
    assert plan.items[0].deal.promotion_id == "p1"


def test_weighed_price_deal_needs_its_minimum_weight():
    tomato = Offer("t", "עגבניה", 6.0, True, "g", 1000, (deal("weighed_price", min_qty=2, price=4.0),))

    assert plan_purchase(WeighedLine(item="tomato", category="c", kg=1.5), [tomato]).cost_agorot == 900
    assert plan_purchase(WeighedLine(item="tomato", category="c", kg=2), [tomato]).cost_agorot == 800


def test_weighed_bundle_of_several_units_is_ignored():
    tomato = Offer("t", "עגבניה", 6.0, True, "g", 1000, (deal(min_qty=2, price=10.0),))

    assert plan_purchase(WeighedLine(item="tomato", category="c", kg=2), [tomato]).cost_agorot == 1200


@pytest.mark.parametrize("seed", range(150))
def test_deal_planner_matches_brute_force(seed):
    import itertools
    import random
    rng = random.Random(seed)
    deals = [deal(price=rng.randint(10, 30), min_qty=rng.choice([2, 3]), max_uses=rng.choice([None, 1, 2]), pid="b"),
             deal("buy_x_get_y", min_qty=3, paid=2, max_uses=rng.choice([None, 1]), pid="x")]
    offers = [soap(rng.randint(5, 15), name, rng.sample(deals, rng.randint(0, 2))) for name in ("a", "b")]
    count = rng.randint(1, 7)

    # Brute force: every split of the count between the products, and every number of uses of each deal.
    best = None
    for n_a in range(count + 1):
        units = {"a": n_a, "b": count - n_a}
        for uses in itertools.product(range(count + 1), repeat=len(deals)):
            cost, left, ok = 0, dict(units), True
            for d, n in zip(deals, uses):
                if d.max_uses is not None and n > d.max_uses:
                    ok = False
                for _ in range(n):
                    holders = [o for o in offers if d in o.deals and left[o.barcode] >= d.min_qty]
                    if not holders:
                        ok = False
                        break
                    o = min(holders, key=lambda o: o.price)
                    left[o.barcode] -= d.min_qty
                    cost += d.discounted_price * 100 if d.kind == "bundle" else o.price_agorot * d.paid_qty
            if ok:
                cost += sum(left[o.barcode] * o.price_agorot for o in offers)
                best = cost if best is None else min(best, cost)

    assert plan_purchase(eggs(count), offers).cost_agorot == best
