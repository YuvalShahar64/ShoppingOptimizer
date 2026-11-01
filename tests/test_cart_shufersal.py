import json

import pytest

from src.cart.base import AddressError, CartError, CartItem, cart_items
from src.cart.shufersal import ShufersalCart, parse_cart, pick, site_code
from src.config import AddressSettings

ADDRESS = AddressSettings(city="באר שבע", street="יעקב כהן", number="10")


def cart_line(code, qty, price, out_of_stock=False):
    """A cart line as /cart/load renders it (trimmed). Every line carries the
    hidden "חסר במלאי" message, in stock or not."""
    extra = " errorCalc miglog-cart-prod-notInStock" if out_of_stock else ""
    return f"""
    <div class="miglog-cart-summary-prod-wrp new miglog-cart-prod-wrp ">
      <article class="miglog-prod miglog-sellingmethod-by_unit miglog-incart miglog-prod{extra}"
               data-product-code="{code}" data-entry-number="0" data-entry-qty="{qty}">
        <h3 class="miglog-text3 miglog-prod-name"><a data-product-code="{code}">שם</a></h3>
        <h3 class="miglog-text3 miglog-bold miglog-notInStock-msg">חסר במלאי</h3>
        <p class="miglog-text2 miglog-prod-totalPrize ">
          {price}
          <span class="sr-only">₪ שקלים חדשים</span></p>
      </article>
    </div>"""


def cart_html(*lines):
    return '<div class="groupKeyDirect hidden">בחירת זמן משלוח</div>' + "".join(lines) + "<p>סה\"כ</p>"


@pytest.mark.parametrize("barcode, code", [
    ("7290000060880", "P_60880"),
    ("shufersal_7290000000022", "P_22"),
    ("7296073706793", "P_7296073706793"),
    ("4800888219510", "P_4800888219510"),
])
def test_site_code_drops_shufersals_own_prefix(barcode, code):
    assert site_code(barcode) == code


STREETS = [{"code": "jeak_9000", "name": "כהן לאונרד"}, {"code": "5c6d_9000", "name": "כהן יעקב"},
           {"code": "418d_9000", "name": "שד בן גוריון"}, {"code": "jlca_9000", "name": "פולה בן גוריון"}]


@pytest.mark.parametrize("wanted, code", [
    ("כהן יעקב", "5c6d_9000"),
    ("יעקב כהן", "5c6d_9000"),            # word order
    ("שדרות בן גוריון", "418d_9000"),     # the site abbreviates שדרות
    ("רחוב כהן לאונרד", "jeak_9000"),
])
def test_pick_matches_the_sites_spelling(wanted, code):
    assert pick(STREETS, wanted, "street")["code"] == code


def test_pick_refuses_a_partial_match_and_lists_the_candidates():
    with pytest.raises(AddressError, match="כהן לאונרד"):
        pick(STREETS, "כהן", "street")


def test_parse_cart_reads_every_line_including_the_last():
    lines = parse_cart(cart_html(cart_line("P_60880", "2.0", "13.00"),
                                 cart_line("P_42015", "1.0", "0.00", out_of_stock=True),
                                 cart_line("P_22", "1.5", "13.35")))

    assert [(l.code, l.quantity, l.price, l.in_stock) for l in lines] == [
        ("P_60880", 2.0, 13.0, True), ("P_42015", 1.0, 0.0, False), ("P_22", 1.5, 13.35, True)]


def test_parse_cart_of_an_empty_cart():
    assert parse_cart(cart_html()) == []


class FakeSite:
    """Answers the adapter's in-page requests the way shufersal.co.il does."""

    def __init__(self, sold=("P_60880", "P_22", "P_42015"), keeps=None, out_of_stock=(), prices=None):
        self.sold, self.out_of_stock = set(sold), set(out_of_stock)
        self.keeps = set(sold) if keeps is None else set(keeps)
        self.prices = prices or {}
        self.cart = {}
        self.address = None
        self.context = self

    def cookies(self):
        return [{"name": "miglog-cart", "value": "guid-1"}]

    def evaluate(self, script, arg):
        if isinstance(arg, list):
            path, body = arg
            return self.post(path, body)
        return self.get(arg)

    def get(self, path):
        if path.startswith("/assortment/cities/"):
            return 200, json.dumps([{"code": "9000", "name": "באר שבע"}])
        if path.startswith("/assortment/streets/"):
            return 200, json.dumps(STREETS)
        if path.startswith("/assortment/test/"):
            return 200, json.dumps(path.rsplit("/", 1)[1] in self.sold)
        if path == "/cart/load":
            return 200, cart_html(*(cart_line(code, qty, 0 if code in self.out_of_stock else self.prices.get(code, 5.0),
                                              out_of_stock=code in self.out_of_stock)
                                    for code, qty in self.cart.items()))
        return 404, "Not Found"

    def post(self, path, body):
        if path.startswith("/assortment/setAddress"):
            self.address = path
            return 200, "true"
        if path == "/cart/add":
            if body["productCode"] in self.keeps:
                self.cart[body["productCode"]] = self.cart.get(body["productCode"], 0) + body["qty"]
            return 200, "<div>cart</div>"
        return 404, "Not Found"


def item(barcode, quantity: float = 1, cost=5.0, unit="packages"):
    return CartItem(barcode=barcode, name=barcode, quantity=quantity, quantity_unit=unit, cost=cost)


def test_fill_sets_the_address_then_adds_what_the_store_sells():
    site = FakeSite(sold=("P_60880", "P_22"), prices={"P_60880": 13.0, "P_22": 13.35})

    report = ShufersalCart(site).fill(
        [item("7290000060880", 2, 13.0), item("7290000042015"), item("shufersal_7290000000022", 1.5, 13.35, "kg")],
        ADDRESS)

    assert "city=9000&street=5c6d_9000&streetNumber=10" in site.address
    assert site.cart == {"P_60880": 2, "P_22": 1.5}
    assert report.address == "כהן יעקב 10, באר שבע" and report.cart_id == "guid-1"
    assert [(a["site_code"], a["site_cost"]) for a in report.added] == [("P_60880", 13.0), ("P_22", 13.35)]
    assert [(n["barcode"], n["reason"]) for n in report.not_added] == [
        ("7290000042015", "not sold for delivery to this address")]
    assert report.as_dict()["site_subtotal"] == 26.35


def test_fill_reports_items_the_cart_dropped_or_holds_out_of_stock():
    site = FakeSite(keeps=("P_60880", "P_22"), out_of_stock=("P_22",))

    report = ShufersalCart(site).fill([item("7290000060880"), item("7290000042015"), item("7290000000022")], ADDRESS)

    assert [a["site_code"] for a in report.added] == ["P_60880"]
    assert {n["barcode"]: n["reason"] for n in report.not_added} == {
        "7290000042015": "the site didn't keep it in the cart",
        "7290000000022": "out of stock at this address (left in the cart at 0)",
    }


def test_fill_adds_a_product_picked_by_two_lines_once():
    site = FakeSite()

    report = ShufersalCart(site).fill([item("7290000060880", 1, 6.5), item("7290000060880", 2, 13.0)], ADDRESS)

    assert site.cart == {"P_60880": 3}
    assert report.added[0]["quantity"] == 3 and report.added[0]["cost"] == 19.5


def test_fill_notes_a_price_or_quantity_the_cart_doesnt_match():
    site = FakeSite(prices={"P_60880": 21.8, "P_22": 13.35})
    site.post_add = site.post

    def post(path, body):
        if path == "/cart/add" and body["productCode"] == "P_22":
            body = {**body, "qty": 1.0}  # the site rounds the weight
        return site.post_add(path, body)

    site.post = post
    report = ShufersalCart(site).fill([item("7290000060880", 2, 19.8), item("7290000000022", 1.5, 13.35, "kg")],
                                      ADDRESS)

    assert [a["notes"] for a in report.added] == [["the cart charges 21.80, not 19.80"],
                                                   ["the cart holds 1, not 1.5"]]


def test_an_address_the_site_doesnt_know_is_an_address_error():
    with pytest.raises(AddressError, match="street"):
        ShufersalCart(FakeSite()).fill([item("7290000060880")], AddressSettings(city="באר שבע", street="אין כזה",
                                                                                number="1"))


def test_a_failed_request_is_a_cart_error():
    site = FakeSite()
    site.get = lambda path: (500, "error")

    with pytest.raises(CartError, match="500"):
        ShufersalCart(site).fill([item("7290000060880")], ADDRESS)


def test_cart_items_flattens_a_chains_lines():
    chain = {"items": [
        {"item": "ספגטי", "products": [{"barcode": "a", "name": "A", "quantity": 2, "quantity_unit": "packages", "cost": 13.0}]},
        {"item": "עגבניות", "products": [{"barcode": "b", "name": "B", "quantity": 1.5, "quantity_unit": "kg", "cost": 13.35}]},
    ]}

    assert cart_items(chain) == [CartItem("a", "A", 2, "packages", 13.0), CartItem("b", "B", 1.5, "kg", 13.35)]
