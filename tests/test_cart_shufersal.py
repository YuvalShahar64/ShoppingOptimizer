import json
from urllib.parse import unquote

import pytest

from src.cart.base import AddressError, CartError, CartItem, cart_items
from src.cart.shufersal import (_LOGGED_IN, _POST_FORM, _SMS, ShufersalCart, parse_cart, pick, site_code,
                                zip_code)
from src.config import AddressSettings

ADDRESS = AddressSettings(city="באר שבע", street="יעקב כהן", number="10")


def cart_line(code, qty, price, out_of_stock=False, name="שם", entry=0):
    """A cart line as /cart/load renders it (trimmed). Every line carries the
    hidden "חסר במלאי" message, in stock or not."""
    extra = " errorCalc miglog-cart-prod-notInStock" if out_of_stock else ""
    return f"""
    <div class="miglog-cart-summary-prod-wrp new miglog-cart-prod-wrp ">
      <article class="miglog-prod miglog-sellingmethod-by_unit miglog-incart miglog-prod{extra}"
               data-product-code="{code}" data-entry-number="{entry}" data-entry-qty="{qty}">
        <h3 class="miglog-text3 miglog-prod-name"><a data-product-code="{code}">{name}</a></h3>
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
    ("7290005287251", "P_5287251"),        # the prefix is 729000, not 7290000
    ("7290111568206", "P_7290111568206"),
    ("7296073706793", "P_7296073706793"),
    ("4800888219510", "P_4800888219510"),
])
def test_site_code_drops_the_729000_prefix(barcode, code):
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
    assert pick(STREETS, wanted, "street") == (next(s for s in STREETS if s["code"] == code), None)


CITIES = [{"code": "3797", "name": "מודיעין עילית"}, {"code": "1200", "name": "מודיעין-מכבים-רעו"},
          {"code": "5000", "name": "תל אביב - יפו"}]


@pytest.mark.parametrize("wanted, code", [
    ("מודיעין-מכבים-רעות", "1200"),   # the site cuts long names short
    ("מודיעין מכבים רעות", "1200"),
    ("תל אביב", "5000"),              # the only name holding all the words
])
def test_pick_finds_a_city_the_site_spells_shorter_or_longer(wanted, code):
    assert pick(CITIES, wanted, "city") == (next(c for c in CITIES if c["code"] == code), None)


@pytest.mark.parametrize("candidates, wanted, code", [
    (STREETS, "כהנ יעקב", "5c6d_9000"),
    (STREETS, "יעקב כהנ", "5c6d_9000"),
    ([{"code": "1", "name": "הרצל"}], "הרצלל", "1"),   # not a name the site cut short: too short for that
    ([{"code": "9000", "name": "באר שבע"}, {"code": "9100", "name": "באר טוביה"}], "באר שבה", "9000"),
])
def test_pick_offers_the_closest_name_for_a_typo_with_a_note(candidates, wanted, code):
    chosen, note = pick(candidates, wanted, "street")

    assert chosen["code"] == code
    assert note is not None and f'"{wanted}"' in note and f'"{chosen["name"]}"' in note


def test_pick_refuses_a_name_unlike_any_it_knows():
    with pytest.raises(AddressError, match="הרצל"):
        pick(STREETS, "הרצל", "street")


def test_pick_refuses_a_partial_match_and_lists_the_candidates():
    with pytest.raises(AddressError, match="כהן לאונרד"):
        pick(STREETS, "כהן", "street")
    with pytest.raises(AddressError, match="מודיעין עילית"):
        pick(CITIES, "מודיעין", "city")


ZIPCODES = [{"code": "7174302", "fromNumber": 21, "toNumber": 21}, {"code": "7174327", "fromNumber": 14, "toNumber": 21},
            {"code": "7170500", "fromNumber": 0, "toNumber": 9999}]


@pytest.mark.parametrize("number, code", [("21", "7174302"), ("15", "7174327"), ("12א", "7170500"), ("1", "7170500")])
def test_zip_code_is_the_narrowest_range_holding_the_number(number, code):
    assert zip_code(ZIPCODES, number) == code


def test_parse_cart_reads_every_line_including_the_last():
    lines = parse_cart(cart_html(cart_line("P_60880", "2.0", "13.00", name="ספגטי"),
                                 cart_line("P_42015", "1.0", "0.00", out_of_stock=True),
                                 cart_line("P_22", "1.5", "13.35")))

    assert [(l.code, l.quantity, l.price, l.in_stock) for l in lines] == [
        ("P_60880", 2.0, 13.0, True), ("P_42015", 1.0, 0.0, False), ("P_22", 1.5, 13.35, True)]
    assert lines[0].name == "ספגטי"
    assert [l.entry_number for l in parse_cart(cart_html(cart_line("P_1", "1", "1", entry=0),
                                                         cart_line("P_2", "1", "1", entry=1)))] == [0, 1]


def test_parse_cart_of_an_empty_cart():
    assert parse_cart(cart_html()) == []


SITE_CITIES = [{"code": "9000", "name": "באר שבע"}, {"code": "9100", "name": "באר טוביה"}]

HOME = {"id": "111", "firstName": "ישראל ", "lastName": "ישראלי", "phone": "0500000000", "defaultAddress": True,
        "city": {"code": "9000", "name": "באר שבע"}, "street": {"code": "5c6d_9000", "name": "כהן יעקב"},
        "streetNumber": "10"}
WORK = {**HOME, "id": "222", "defaultAddress": False, "street": {"code": "418d_9000", "name": "שד בן גוריון"},
        "streetNumber": "3"}


class FakeSite:
    """Answers the adapter's in-page requests the way shufersal.co.il does for
    a logged-in shopper."""

    def __init__(self, sold=("P_60880", "P_22", "P_42015"), keeps=None, out_of_stock=(), prices=None,
                 addresses=(HOME, WORK), sms=True, cart=None):
        self.sold, self.out_of_stock = set(sold), set(out_of_stock)
        self.keeps = set(sold) if keeps is None else set(keeps)
        self.prices = prices or {}
        self.cart = dict(cart or {})
        self.addresses = [dict(a) for a in addresses]
        self.selected = self.addresses[0]["id"] if self.addresses else None
        self.sms, self.sms_sent_to = sms, None
        self.added = []
        # Lines the site refuses to remove.
        self.sticky = set()
        # Site codes asked about with /assortment/test, and the guest's address.
        self.asked = []
        self.zone = None

    def evaluate(self, script, arg=None):
        if script == _LOGGED_IN:
            return True
        if script == _SMS:
            self.sms_sent_to = arg[0]
            return self.sms
        if script == _POST_FORM:
            return self.post_form(*arg)
        if isinstance(arg, list):
            return self.post(*arg)
        return self.get(arg)

    def get(self, path):
        # Like the site, cities and streets are found by a prefix of their name.
        if path.startswith("/assortment/cities/"):
            return 200, json.dumps(self._starting(SITE_CITIES, path))
        if path.startswith("/assortment/streets/"):
            return 200, json.dumps(self._starting(STREETS, path))
        if path.startswith("/assortment/zipcodes/"):
            return 200, json.dumps([{"code": "8437400", "fromNumber": 0, "toNumber": 9999}])
        if path.startswith("/assortment/test/"):
            self.asked.append(path.rsplit("/", 1)[1])
            return 200, json.dumps(path.rsplit("/", 1)[1] in self.sold)
        if path == "/checkout/address/list":
            return 200, json.dumps(self.addresses)
        if path == "/checkout/address/getSelectedAddress":
            return 200, json.dumps(next((a for a in self.addresses if a["id"] == self.selected), None))
        if path == "/cart/load":
            return 200, cart_html(*(cart_line(code, qty, 0 if code in self.out_of_stock else self.prices.get(code, 5.0),
                                              out_of_stock=code in self.out_of_stock, name=f"name {code}", entry=n)
                                    for n, (code, qty) in enumerate(self.cart.items())))
        return 404, "Not Found"

    def post_form(self, path, body):
        # /cart/update?entryNumber=N&qty=0 removes the cart's Nth line.
        if path.startswith("/cart/update?") and "qty=0" in path and body == "quantity=0":
            entry = int(path.split("entryNumber=")[1].split("&")[0])
            code = list(self.cart)[entry]
            if code not in self.sticky:
                del self.cart[code]
            return 200, "<div>cart</div>"
        return 404, "Not Found"

    @staticmethod
    def _starting(names, path):
        prefix = unquote(path.rsplit("/", 1)[1])
        return [n for n in names if n["name"].startswith(prefix)]

    def post(self, path, body):
        if path.startswith("/assortment/setAddress?"):
            self.zone = path.split("?", 1)[1]
            return 200, "true"
        if path == "/checkout/address/add":
            self.added.append(body)
            entry = {"id": "333", "city": {"code": body["cityCode"]}, "street": {"code": body["streetCode"]},
                     "streetNumber": body["streetNumber"]}
            self.addresses.append(entry)
            return 201, json.dumps(entry)
        if path == "/checkout/address/select-cart-address":
            if any(a["id"] == body["addressCode"] for a in self.addresses):
                self.selected = body["addressCode"]
            return 200, "true"
        if path == "/cart/add":
            # Like the logged-in site, sets the line's quantity.
            if body["productCode"] in self.keeps:
                self.cart[body["productCode"]] = body["qty"]
            return 200, "<div>cart</div>"
        return 404, "Not Found"


def item(barcode, quantity: float = 1, cost=5.0, unit="packages"):
    return CartItem(barcode=barcode, name=barcode, quantity=quantity, quantity_unit=unit, cost=cost)


def test_a_saved_address_is_found_and_selected():
    site = FakeSite()
    cart = ShufersalCart(site)

    destination = cart.find_address(AddressSettings(city="באר שבע", street="שדרות בן גוריון", number="3"))
    cart.select_address(destination.saved_id, destination.label)

    assert destination.saved_id == "222" and destination.new_address is None
    assert destination.label == "שד בן גוריון 3, באר שבע"
    assert site.selected == "222" and site.added == []


def test_a_missing_address_is_added_with_the_default_addresss_name_and_phone():
    site = FakeSite()
    cart = ShufersalCart(site)

    destination = cart.find_address(AddressSettings(city="באר שבע", street="כהן לאונרד", number="7"))
    address_id = cart.add_address(destination, 60_000)
    cart.select_address(address_id, destination.label)

    assert destination.saved_id is None and site.sms_sent_to == "0500000000"
    assert site.added == [destination.new_address]
    assert {k: site.added[0][k] for k in ("firstName", "lastName", "phoneNumber", "cityCode", "streetCode",
                                          "streetNumber", "zipCode", "defaultAddress")} == {
        "firstName": "ישראל", "lastName": "ישראלי", "phoneNumber": "0500000000", "cityCode": "9000",
        "streetCode": "jeak_9000", "streetNumber": "7", "zipCode": "8437400", "defaultAddress": False}
    assert site.selected == "333"


def test_a_misspelled_city_and_street_are_found_by_their_closest_names_with_notes():
    destination = ShufersalCart(FakeSite()).find_address(AddressSettings(city="באר שבה", street="כהנ יעקב",
                                                                         number="10"))

    assert destination.saved_id == "111" and destination.label == "כהן יעקב 10, באר שבע"
    assert len(destination.notes) == 2
    assert '"באר שבה"' in destination.notes[0] and '"כהנ יעקב"' in destination.notes[1]


def test_a_guest_sets_the_resolved_address_and_asks_per_barcode():
    site = FakeSite(sold=("P_60880",))
    cart = ShufersalCart(site)

    cart.set_zone(cart.resolve_address(ADDRESS))

    assert site.zone == "city=9000&street=5c6d_9000&streetNumber=10"
    assert cart.sold(["7290000060880", "7290000042015"]) == {"7290000060880": True, "7290000042015": False}
    assert site.asked == ["P_60880", "P_42015"]


def test_an_exact_address_has_no_notes():
    assert ShufersalCart(FakeSite()).find_address(ADDRESS).notes == []


def test_no_address_is_added_without_the_sms_code():
    site = FakeSite(sms=False)
    cart = ShufersalCart(site)

    with pytest.raises(CartError, match="SMS"):
        cart.add_address(cart.find_address(AddressSettings(city="באר שבע", street="כהן לאונרד", number="7")), 60_000)
    assert site.added == []


def test_an_account_with_no_saved_address_is_an_address_error():
    with pytest.raises(AddressError, match="no saved address"):
        ShufersalCart(FakeSite(addresses=())).find_address(ADDRESS)


def test_an_address_the_site_doesnt_know_is_an_address_error():
    with pytest.raises(AddressError, match="street"):
        ShufersalCart(FakeSite()).find_address(AddressSettings(city="באר שבע", street="אין כזה", number="1"))


def test_a_selection_the_site_didnt_make_is_an_address_error():
    with pytest.raises(AddressError, match="didn't switch"):
        ShufersalCart(FakeSite()).select_address("999", "somewhere")


def test_fill_adds_every_item_without_asking_about_stock():
    # Stock was checked before optimizing (src/stock/); fill only adds and reads back.
    site = FakeSite(prices={"P_60880": 13.0, "P_22": 13.35})

    report = ShufersalCart(site).fill(
        [item("7290000060880", 2, 13.0), item("shufersal_7290000000022", 1.5, 13.35, "kg")], "כהן יעקב 10, באר שבע")

    assert site.cart == {"P_60880": 2, "P_22": 1.5} and site.asked == []
    assert [(a["site_code"], a["site_cost"], a["notes"]) for a in report.added] == [
        ("P_60880", 13.0, []), ("P_22", 13.35, [])]
    assert report.removed == [] and report.as_dict()["site_subtotal"] == 26.35


def test_fill_removes_items_the_cart_dropped_or_holds_out_of_stock():
    site = FakeSite(keeps=("P_60880", "P_22"), out_of_stock=("P_22",))

    report = ShufersalCart(site).fill([item("7290000060880"), item("7290000042015"), item("7290000000022")], "x")

    assert [a["site_code"] for a in report.added] == ["P_60880"]
    assert {r["barcode"]: r["reason"] for r in report.removed} == {
        "7290000042015": "out of stock at this address",
        "7290000000022": "out of stock at this address",
    }


def test_fill_leaves_what_was_already_in_the_cart_and_reports_it():
    site = FakeSite(cart={"P_99": 1, "P_60880": 1})

    report = ShufersalCart(site).fill([item("7290000060880", 2, 10.0)], "x")

    assert site.cart == {"P_99": 1, "P_60880": 3}
    assert [(e["site_code"], e["site_quantity"], e["in_stock"]) for e in report.existing] == [
        ("P_99", 1, True), ("P_60880", 1, True)]
    assert report.existing[0]["name"] == "name P_99"
    assert report.added[0]["site_quantity"] == 2 and report.added[0]["notes"] == []


def test_fill_with_clear_removes_the_earlier_lines_first():
    site = FakeSite(cart={"P_99": 1, "P_60880": 1, "P_7": 3})

    report = ShufersalCart(site).fill([item("7290000060880", 2, 10.0)], "x", clear=True)

    assert site.cart == {"P_60880": 2}
    assert [c["site_code"] for c in report.cleared] == ["P_99", "P_60880", "P_7"]
    assert report.existing == [] and report.added[0]["site_quantity"] == 2


def test_a_line_the_site_wont_remove_stays_listed_as_existing():
    site = FakeSite(cart={"P_99": 1, "P_7": 3})
    site.sticky = {"P_7"}

    report = ShufersalCart(site).fill([item("7290000060880")], "x", clear=True)

    assert [c["site_code"] for c in report.cleared] == ["P_99"]
    assert [e["site_code"] for e in report.existing] == ["P_7"]


def test_fill_adds_a_product_picked_by_two_lines_once():
    site = FakeSite()

    report = ShufersalCart(site).fill([item("7290000060880", 1, 6.5), item("7290000060880", 2, 13.0)], "x")

    assert site.cart == {"P_60880": 3}
    assert report.added[0]["quantity"] == 3 and report.added[0]["cost"] == 19.5


def test_fill_notes_a_price_or_quantity_the_cart_doesnt_match():
    site = FakeSite(prices={"P_60880": 21.8, "P_22": 13.35})
    post = site.post

    def rounding_post(path, body):
        if path == "/cart/add" and body["productCode"] == "P_22":
            body = {**body, "qty": 1.0}  # the site rounds the weight
        return post(path, body)

    site.post = rounding_post
    report = ShufersalCart(site).fill([item("7290000060880", 2, 19.8), item("7290000000022", 1.5, 13.35, "kg")], "x")

    assert [a["notes"] for a in report.added] == [["the cart charges 21.80, not 19.80"],
                                                   ["the cart holds 1, not 1.5"]]


def test_a_failed_request_is_a_cart_error():
    site = FakeSite()
    site.get = lambda path: (500, "error")

    with pytest.raises(CartError, match="500"):
        ShufersalCart(site).fill([item("7290000060880")], "x")


def test_cart_items_flattens_a_chains_lines():
    chain = {"items": [
        {"item": "ספגטי", "products": [{"barcode": "a", "name": "A", "quantity": 2, "quantity_unit": "packages", "cost": 13.0}]},
        {"item": "עגבניות", "products": [{"barcode": "b", "name": "B", "quantity": 1.5, "quantity_unit": "kg", "cost": 13.35}]},
    ]}

    assert cart_items(chain) == [CartItem("a", "A", 2, "packages", 13.0), CartItem("b", "B", 1.5, "kg", 13.35)]
