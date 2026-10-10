import itertools
import json
import random

import pytest

from src.optimizer.basket import CountedLine, WeighedLine
from src.optimizer.core import DeliveryRules, delivery_rules, optimize, solve
from src.optimizer.offers import Chain, LineOffers, OfferTable, UnavailableItem
from src.optimizer.purchase import Deal, Offer, PlannedItem, PurchasePlan

A, B, C = "rami", "shufersal", "victory"
FEE = DeliveryRules(fee=3590)


def total(solution):
    return solution.total


def chains_used(solution):
    return sorted(solution.delivery)


# --- The old optimizer's scenarios, now with a 35.90 fee ------------------------

def test_split_wins_when_savings_beat_the_second_fee():
    # Each chain is 40 NIS cheaper on one item, more than the extra 35.90 fee.
    costs = [{A: 9000, B: 5000}, {A: 3500, B: 7500}, {A: 680, B: 680}]

    solution = solve(costs, {A: FEE, B: FEE}, [A, B])

    assert chains_used(solution) == [A, B]
    assert solution.assignment == {0: B, 1: A, 2: A}
    assert (solution.groceries, total(solution)) == (9180, 9180 + 2 * 3590)


def test_single_chain_wins_when_savings_are_below_the_fee():
    costs = [{A: 5500, B: 5000}, {A: 3500, B: 4000}, {A: 680, B: 680}]

    solution = solve(costs, {A: FEE, B: FEE}, [A, B])

    assert chains_used(solution) == [A]
    assert total(solution) == 9680 + 3590


def test_tie_goes_to_the_chain_listed_first():
    costs = [{A: 5500, B: 5000}, {A: 3500, B: 4000}]

    assert chains_used(solve(costs, {A: FEE, B: FEE}, [A, B])) == [A]
    assert chains_used(solve(costs, {A: FEE, B: FEE}, [B, A])) == [B]


def test_item_sold_by_one_chain_forces_that_chain():
    # Only B sells item 1, so B is used; item 0 is 20 NIS cheaper at A, less
    # than a second fee, so it goes to B too.
    costs = [{A: 7000, B: 9000}, {B: 1500}]

    solution = solve(costs, {A: FEE, B: FEE}, [A, B])

    assert solution.assignment == {0: B, 1: B}


def test_empty_basket_costs_nothing():
    solution = solve([], {A: FEE}, [A])

    assert (solution.assignment, total(solution)) == ({}, 0)


# --- Delivery rules ---------------------------------------------------------------

def test_paying_more_on_an_item_to_reach_free_delivery():
    # Buying everything at A costs 1 NIS more in groceries but reaches A's
    # 150 NIS free-delivery threshold, saving the fee.
    rules = {A: DeliveryRules(fee=3590, free_threshold=15000), B: FEE}
    costs = [{A: 10000, B: 10000}, {A: 5000, B: 4900}]

    solution = solve(costs, rules, [B, A])

    assert solution.assignment == {0: A, 1: A}
    assert solution.delivery == {A: 0}
    assert total(solution) == 15000


def test_below_threshold_pays_the_fee():
    rules = {A: DeliveryRules(fee=3590, free_threshold=15000)}

    solution = solve([{A: 10000}], rules, [A])

    assert solution.delivery == {A: 3590}


def test_minimum_order_keeps_a_small_order_off_a_chain():
    # With free delivery, buying item 1 at B would save 5 NIS, but a 20 NIS
    # order can't meet B's 100 NIS minimum.
    costs = [{A: 5000}, {A: 2500, B: 2000}]

    without_minimum = solve(costs, {A: FEE, B: DeliveryRules(fee=0)}, [A, B])
    with_minimum = solve(costs, {A: FEE, B: DeliveryRules(fee=0, min_order=10000)}, [A, B])

    assert chains_used(without_minimum) == [A, B]
    assert chains_used(with_minimum) == [A]


def test_unreachable_minimum_order_has_no_solution():
    rules = {A: DeliveryRules(fee=3590, min_order=20000)}

    assert solve([{A: 5000}], rules, [A]) is None


def brute_force(costs, rules, chains):
    """The cheapest total over every possible assignment, or None."""
    best = None
    for choice in itertools.product(chains, repeat=len(costs)):
        if any(c not in costs[l] for l, c in enumerate(choice)):
            continue
        subtotals = {}
        for l, c in enumerate(choice):
            subtotals[c] = subtotals.get(c, 0) + costs[l][c]
        if any(rules[c].min_order and s < rules[c].min_order for c, s in subtotals.items()):
            continue
        fees = sum(0 if rules[c].free_threshold and s >= rules[c].free_threshold else rules[c].fee
                   for c, s in subtotals.items())
        cost = sum(subtotals.values()) + fees
        best = cost if best is None else min(best, cost)
    return best


@pytest.mark.parametrize("seed", range(300))
def test_matches_brute_force_on_random_baskets(seed):
    rng = random.Random(seed)
    chains = [A, B, C][: rng.randint(1, 3)]
    rules = {
        c: DeliveryRules(
            fee=rng.choice([0, 2990, 3590]),
            free_threshold=rng.choice([None, 8000, 15000]),
            min_order=rng.choice([None, 5000, 12000]),
        )
        for c in chains
    }
    costs = []
    for _ in range(rng.randint(1, 5)):
        sellers = [c for c in chains if rng.random() < 0.8] or [rng.choice(chains)]
        costs.append({c: rng.randint(500, 9000) for c in sellers})

    solution = solve(costs, rules, chains)
    expected = brute_force(costs, rules, chains)

    if expected is None:
        assert solution is None
    else:
        assert total(solution) == expected


# --- optimize(): from offers to the JSON result ----------------------------------

def plan(barcode, name, quantity, agorot):
    offer = Offer(barcode, name, agorot / 100 / quantity, False, "unit", 1)
    return PurchasePlan([PlannedItem(offer, quantity, agorot)], agorot)


def table_with(lines, unavailable=(), stale=False):
    chains = [Chain(A, "רמי לוי", "039", "מרלוג אינטרנט", "2026-10-09", True),
              Chain(B, "שופרסל", "413", "שופרסל ONLINE", "2026-10-09", not stale)]
    return OfferTable(chains, lines, list(unavailable))


def eggs_line(**plans):
    return LineOffers(CountedLine(item="ביצים", category="eggs", count=2), plans)


def test_optimize_returns_the_basket_as_json():
    lines = [eggs_line(**{A: plan("e", "ביצים 12", 2, 2800), B: plan("e", "ביצים 12", 2, 2848)})]

    result = optimize(table_with(lines), {A: FEE, B: FEE})

    assert result["status"] == "success"
    assert result["summary"] == {"chains_used": 1, "delivery_total": 35.9, "groceries_total": 28.0, "grand_total": 63.9,
                                 "deal_savings": 0.0}
    [chain] = result["chains"]
    assert (chain["chain_name"], chain["prices_date"], chain["free_delivery"]) == ("רמי לוי", "2026-10-09", False)
    assert chain["items"] == [{"item": "ביצים", "cost": 28.0, "notes": [],
                               "products": [{"barcode": "e", "name": "ביצים 12", "quantity": 2, "quantity_unit": "packages",
                                             "unit_price": 14.0, "cost": 28.0}]}]
    json.dumps(result, ensure_ascii=False)


def test_optimize_shows_the_deals_used_and_what_they_saved():
    deal = Deal("p1", "2 ב-25", "bundle", 2, discounted_price=25.0)
    offer = Offer("e", "ביצים 12", 14.0, False, "unit", 1, (deal,))
    lines = [eggs_line(**{A: PurchasePlan([PlannedItem(offer, 2, 2500, deal, 300)], 2500)})]

    result = optimize(table_with(lines), {A: FEE, B: FEE})

    [chain] = result["chains"]
    assert chain["items"][0]["products"] == [{"barcode": "e", "name": "ביצים 12", "quantity": 2,
                                              "quantity_unit": "packages", "unit_price": 14.0, "cost": 25.0,
                                              "deal": {"description": "2 ב-25", "saving": 3.0}}]
    assert chain["deal_savings"] == 3.0 and result["summary"]["deal_savings"] == 3.0


def test_weighed_products_show_kilos_and_the_price_per_kilo():
    tomato = Offer("t", "עגבניה", 4.9, True, "g", 1000)
    lines = [LineOffers(WeighedLine(item="עגבניות", category="tomato", kg=1.5),
                        {A: PurchasePlan([PlannedItem(tomato, 1.5, 735)], 735)})]

    [product] = optimize(table_with(lines), {A: FEE, B: FEE})["chains"][0]["items"][0]["products"]

    assert (product["quantity"], product["quantity_unit"], product["unit_price"]) == (1.5, "kg", 4.9)


def test_a_deals_limit_per_order_is_shown():
    deal = Deal("p1", "טונה ב-7.90", "bundle", 1, discounted_price=7.9, max_uses=2)
    offer = Offer("t", "טונה", 12.7, False, "unit", 1, (deal,))
    lines = [eggs_line(**{A: PurchasePlan([PlannedItem(offer, 2, 1580, deal, 960)], 1580)})]

    [product] = optimize(table_with(lines), {A: FEE, B: FEE})["chains"][0]["items"][0]["products"]

    assert product["deal"] == {"description": "טונה ב-7.90", "saving": 9.6, "limit_per_order": 2}


def test_optimize_warns_when_a_limited_deal_is_counted_on_two_lines():
    deal = Deal("p1", "2 ב-25 עד פעם אחת", "bundle", 2, discounted_price=25.0, max_uses=1)
    offer = Offer("e", "ביצים 12", 14.0, False, "unit", 1, (deal,))
    deal_plan = PurchasePlan([PlannedItem(offer, 2, 2500, deal, 300)], 2500)
    lines = [eggs_line(**{A: deal_plan}), eggs_line(**{A: deal_plan})]

    result = optimize(table_with(lines), {A: FEE, B: FEE})

    assert result["warnings"] == ["רמי לוי: the deal \"2 ב-25 עד פעם אחת\" is limited to 1 per order and was "
                                  "counted on 2 lines; the total may be slightly low"]


def test_optimize_reports_unavailable_items_as_partial():
    missing = UnavailableItem(CountedLine(item="קוויאר", category="caviar", count=1), "no_match")
    lines = [eggs_line(**{A: plan("e", "ביצים 12", 2, 2800)})]

    result = optimize(table_with(lines, [missing]), {A: FEE, B: FEE})

    assert result["status"] == "partial"
    assert result["unavailable_items"] == [
        {"item": "קוויאר", "reason": "no_match", "message": "We couldn't find anything matching this item"}]


def test_optimize_skips_stale_chains_and_warns():
    lines = [eggs_line(**{A: plan("e", "ביצים 12", 2, 2800)})]

    result = optimize(table_with(lines, stale=True), {A: FEE})

    assert result["warnings"] == ["שופרסל prices are from 2026-10-09, older than 2 days; it was left out"]


def test_optimize_with_nothing_buyable_is_an_error():
    missing = UnavailableItem(CountedLine(item="קוויאר", category="caviar", count=1), "no_match")

    result = optimize(table_with([], [missing]), {A: FEE, B: FEE})

    assert (result["status"], result["message"]) == ("error", "Nothing on the list can be bought")
    assert result["unavailable_items"][0]["reason"] == "no_match"


def test_optimize_with_unreachable_minimum_order_is_an_error():
    lines = [eggs_line(**{A: plan("e", "ביצים 12", 2, 2800)})]

    result = optimize(table_with(lines), {A: DeliveryRules(fee=0, min_order=50000), B: FEE})

    assert result["status"] == "error"


def test_configured_delivery_rules_are_35_90_with_no_threshold_or_minimum():
    assert delivery_rules(["7290058140886", "7290027600007"]) == {
        "7290058140886": DeliveryRules(fee=3590),
        "7290027600007": DeliveryRules(fee=3590),
    }


def test_club_members_pay_the_member_delivery_fee(monkeypatch):
    from src.config import settings
    rami = settings.optimizer.delivery["RamiLevy"]
    monkeypatch.setattr(rami, "club_member", True)

    assert delivery_rules(["7290058140886"]) == {"7290058140886": DeliveryRules(fee=2990)}


def test_member_fee_is_ignored_for_non_members():
    from src.config import settings
    assert settings.optimizer.delivery["RamiLevy"].club_member is False
    assert delivery_rules(["7290058140886"])["7290058140886"].fee == 3590
