"""
Fills the shopper's own cart on shufersal.co.il, logged in with a saved session
(see src/cart/runner.py), and answers which products the store delivering to
an address sells, as a guest (see src/stock/).

Every request is sent from inside a page of the site, with the page's own
CSRF token and cookies, the way the site's scripts send them:
    GET  /assortment/cities/<name>                       -> [{code, name}]
    GET  /assortment/streets/<city code>/<prefix>        -> [{code, name}]
    GET  /assortment/zipcodes/<city code>/<street code>  -> [{code, fromNumber, toNumber}]
    POST /assortment/setAddress?city=&street=&streetNumber=   a guest's delivery address
    GET  /checkout/address/list                          -> the account's saved addresses
    POST /checkout/address/add                           a new saved address (needs an SMS code)
    POST /checkout/address/select-cart-address           {addressCode}: deliver this cart there
    GET  /checkout/address/getSelectedAddress
    GET  /assortment/test/<code>                         -> whether the selected address's store sells it
    POST /cart/add                                       {productCode, qty, ...}; sets the line's quantity
    POST /cart/update?entryNumber=&qty=0                 removes a line
    GET  /cart/load                                      -> the cart, as HTML
Stock depends on the delivery address (stores differ by zone, even within a
city), so the address is selected before anything is checked or added.

Site product codes are "P_" + the barcode, with a 729000 prefix and the zeros
after it dropped: 7290000060880 -> P_60880, 7290005287251 -> P_5287251,
shufersal_7290000000022 -> P_22. Other barcodes are kept whole
(7290111568206 -> P_7290111568206).
"""
import json
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

from src.cart.base import AddressError, CartError, CartItem, CartLine, FillReport
from src.chains import CHAINS
from src.config import AddressSettings

HOME_URL = "https://www.shufersal.co.il/online/he/"
LOGIN_URL = HOME_URL + "login"
# Where the shopper takes over: the cart summary, where they see the cart and
# go straight on to a delivery hour and payment. Opening it directly saves a
# click and a step.
CHECKOUT_URL = HOME_URL + "cart/cartsummary"

_TIMEOUT_MS = 60_000
_OWN_PREFIX = "729000"
_SLUG_PREFIX = CHAINS["Shufersal"].slug + "_"

_GET = """async (path) => {
  const r = await fetch(ACC.config.encodedContextPath + path, {headers: {'Accept': 'application/json'}});
  return [r.status, await r.text()];
}"""
_POST = """async ([path, body]) => {
  const r = await fetch(ACC.config.encodedContextPath + path, {method: 'POST',
    headers: {'Content-Type': 'application/json', 'Accept': 'application/json', 'CSRFToken': ACC.config.CSRFToken},
    body: JSON.stringify(body)});
  return [r.status, await r.text()];
}"""
_POST_FORM = """async ([path, body]) => {
  const r = await fetch(ACC.config.encodedContextPath + path, {method: 'POST',
    headers: {'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8', 'CSRFToken': ACC.config.CSRFToken},
    body});
  return [r.status, await r.text()];
}"""
_LOGGED_IN ="() => !!(window.miglog && miglog.account && miglog.account.anonymous === false)"
# The site's own SMS popup, as it shows before saving an address: Shufersal texts
# the account's phone a code and the shopper types it. Resolves true once the
# code is accepted, false on timeout.
_SMS = """([phone, ms]) => new Promise((resolve) => {
  miglog.eventEmitter.addListener('validateOtp:ajaxOtpPopup', () => resolve(true));
  ACC.loadHtmlOtp(phone);
  setTimeout(() => resolve(false), ms);
})"""

# Street names the shopper may write in full that the site abbreviates or omits.
_STREET_WORDS = {"שדרות": "שד", "שד'": "שד", "רחוב": "", "רח'": "", "רח": ""}
# How similar (0-1) a name the site knows must be to the one written to be
# offered as what the shopper meant; a typo scores about 0.85, another street far less.
_CLOSE_ENOUGH = 0.6
# The site keeps long city names cut short ("מודיעין-מכבים-רעו", 17 letters);
# a shorter name that starts the one written is a different place or a typo.
_CUT_SHORT_FROM = 15


def site_code(barcode: str) -> str:
    code = barcode[len(_SLUG_PREFIX):] if barcode.startswith(_SLUG_PREFIX) else barcode
    if code.startswith(_OWN_PREFIX):
        code = code[len(_OWN_PREFIX):].lstrip("0") or "0"
    return "P_" + code


def pick(candidates: List[Dict[str, Any]], wanted: str, what: str) -> Tuple[Dict[str, Any], Optional[str]]:
    """The candidate named `wanted`, and None: exactly, else with the same words
    in any order ("יעקב כהן" is filed as "כהן יעקב"), else a name the site cut
    short ("מודיעין-מכבים-רעו"), else the only name holding all the words
    ("תל אביב - יפו"). Failing those, the most similar name, if close enough
    (a typo: "כהנ יעקב"), with a note saying so, for the shopper to confirm."""
    target = _words(wanted)
    joined = " ".join(target)
    tiers = [
        lambda words: words == target,
        lambda words: sorted(words) == sorted(target),
        lambda words: (len(" ".join(words)) >= _CUT_SHORT_FROM and joined.startswith(" ".join(words))),
    ]
    for matches in tiers:
        found = [c for c in candidates if matches(_words(c["name"]))]
        if found:
            return found[0], None
    containing = [c for c in candidates if set(target) <= set(_words(c["name"]))]
    if len(containing) == 1:
        return containing[0], None
    # Several names hold all the words ("מודיעין"): that's ambiguous, not a typo.
    if candidates and not containing:
        closest = max(candidates, key=lambda c: _similarity(c["name"], wanted))
        if _similarity(closest["name"], wanted) >= _CLOSE_ENOUGH:
            return closest, f"Shufersal has no {what} \"{wanted}\"; the closest is \"{closest['name']}\""
    names = ", ".join(c["name"] for c in candidates) or "none"
    raise AddressError(f"Shufersal doesn't know the {what} \"{wanted}\" (closest: {names})")


def _similarity(name: str, wanted: str) -> float:
    # Word order doesn't count: the site files "יעקב כהן" as "כהן יעקב".
    return SequenceMatcher(None, " ".join(sorted(_words(name))), " ".join(sorted(_words(wanted)))).ratio()


def _words(name: str) -> List[str]:
    words = [_STREET_WORDS.get(w, w) for w in re.sub(r'["״׳.,-]', " ", name).split()]
    return [w for w in words if w]


def zip_code(zipcodes: List[Dict[str, Any]], number: str) -> Optional[str]:
    """The zip code of a house number: the narrowest range that holds it."""
    digits = re.match(r"\d+", number)
    if not digits:
        return None
    n = int(digits.group())
    holding = [z for z in zipcodes if z["fromNumber"] <= n <= z["toNumber"]]
    return min(holding, key=lambda z: z["toNumber"] - z["fromNumber"])["code"] if holding else None


def parse_cart(html: str) -> List[CartLine]:
    parser = _CartParser()
    parser.feed(html)
    parser.close()
    return parser.lines


class _CartParser(HTMLParser):
    """Each cart line is an <article data-product-code data-entry-qty> holding
    its name (.miglog-prod-name) and price (.miglog-prod-totalPrize).
    Out-of-stock lines carry the class miglog-cart-prod-notInStock. (Every line
    also has a hidden "out of stock" message, so the text says nothing.)"""

    def __init__(self):
        super().__init__()
        self.lines: List[CartLine] = []
        self._line: Optional[dict] = None
        self._in = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = (attrs.get("class") or "").split()
        if tag == "article" and "miglog-prod" in classes and attrs.get("data-product-code"):
            self._close_line()
            self._line = {"code": attrs["data-product-code"], "quantity": float(attrs.get("data-entry-qty") or 0),
                          "price": None, "in_stock": "miglog-cart-prod-notInStock" not in classes, "name": "",
                          "entry_number": int(attrs.get("data-entry-number") or 0)}
        elif self._line is not None and "miglog-prod-totalPrize" in classes:
            self._in = "price"
        elif self._line is not None and "miglog-prod-name" in classes and not self._line["name"]:
            self._in = "name"

    def handle_data(self, data):
        if self._line is None or self._in is None:
            return
        if self._in == "name" and data.strip():
            self._line["name"] = data.strip()
            self._in = None
        elif self._in == "price":
            match = re.search(r"\d+(?:\.\d+)?", data.replace(",", ""))
            if match:
                self._line["price"] = float(match.group())
                self._in = None

    def close(self):
        super().close()
        self._close_line()

    def _close_line(self):
        if self._line is not None:
            self.lines.append(CartLine(**self._line))
        self._line = None
        self._in = None


@dataclass
class Resolved:
    """An address as the site knows it: its city and street records, the house
    number, a label, and notes for the parts inferred from a misspelling."""
    city: Dict[str, Any]
    street: Dict[str, Any]
    number: str
    label: str
    notes: List[str] = field(default_factory=list)


@dataclass
class Destination:
    """The delivery address on the site: a saved address of the account, or the
    one to add (`saved_id` None)."""
    label: str
    saved_id: Optional[str]
    new_address: Optional[Dict[str, Any]]
    # Set when the city or street was inferred from a name the site doesn't
    # know; the shopper confirms it before it's used.
    notes: List[str] = field(default_factory=list)


class ShufersalCart:
    """The account's cart, driven from a page of shufersal.co.il (Playwright, sync API)."""

    login_url = LOGIN_URL
    checkout_url = CHECKOUT_URL

    def __init__(self, page):
        self._page = page

    @classmethod
    def open(cls, context, url: str = HOME_URL) -> "ShufersalCart":
        page = context.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=_TIMEOUT_MS)
        page.wait_for_function("() => window.ACC && ACC.config && ACC.config.CSRFToken", timeout=_TIMEOUT_MS)
        return cls(page)

    def logged_in(self) -> bool:
        return bool(self._page.evaluate(_LOGGED_IN))

    def wait(self, ms: int) -> None:
        self._page.wait_for_timeout(ms)

    def resolve_address(self, address: AddressSettings) -> Resolved:
        """`address` in the site's own spelling and codes, with a note for each
        part inferred from a name the site doesn't know."""
        city, city_note = pick(self._search("/assortment/cities", address.city), address.city, "city")
        street, street_note = pick(self._search(f"/assortment/streets/{quote(city['code'])}", address.street),
                                   address.street, "street")
        return Resolved(city, street, address.number, f"{street['name']} {address.number}, {city['name']}",
                        [note for note in (city_note, street_note) if note])

    def set_zone(self, resolved: Resolved) -> None:
        """Sets the delivery address for this browser, without logging in, so
        stock answers are for that address's store."""
        answer = self._post(f"/assortment/setAddress?city={quote(resolved.city['code'])}"
                            f"&street={quote(resolved.street['code'])}&streetNumber={quote(resolved.number)}", {})
        if answer.strip() != "true":
            raise AddressError(f"Shufersal doesn't deliver to {resolved.label}")

    def sold(self, barcodes: List[str]) -> Dict[str, bool]:
        """Whether the store delivering to the current address sells each barcode."""
        return {barcode: self.sells(site_code(barcode)) for barcode in barcodes}

    def find_address(self, address: AddressSettings) -> Destination:
        """The account's saved address matching `address`, or the one to add."""
        resolved = self.resolve_address(address)
        city, street, notes, label = resolved.city, resolved.street, resolved.notes, resolved.label
        saved = self._get_json("/checkout/address/list")
        for entry in saved:
            if ((entry.get("city") or {}).get("code") == city["code"]
                    and (entry.get("street") or {}).get("code") == street["code"]
                    and str(entry.get("streetNumber")).strip() == address.number.strip()):
                return Destination(label, entry["id"], None, notes)
        # A new address gets the name and phone of the account's default one.
        owner = next((a for a in saved if a.get("defaultAddress")), saved[0] if saved else None)
        if owner is None:
            raise AddressError("Your Shufersal account has no saved address to copy a name and phone from; "
                               "add one on the site once")
        zipcodes = self._get_json(f"/assortment/zipcodes/{quote(city['code'])}/{quote(street['code'])}")
        return Destination(label, None, {
            "firstName": (owner.get("firstName") or "").strip(), "lastName": (owner.get("lastName") or "").strip(),
            "addressName": f"{street['name']} {address.number}", "cityCode": city["code"],
            "streetCode": street["code"], "streetNumber": address.number, "zipCode": zip_code(zipcodes, address.number),
            "phoneNumber": owner.get("phone"), "building": False, "comments": None, "entrance": None,
            "apartmentNumber": None, "floor": None, "elevator": False, "defaultAddress": False,
            "preferredPOSAreaNumber": None, "preferredPOSId": None,
        }, notes)

    def add_address(self, destination: Destination, timeout_ms: int) -> str:
        """Saves a new address to the account, after the site's SMS popup: the
        shopper types the code Shufersal texts them. Needs a visible page."""
        assert destination.new_address is not None
        if not self._page.evaluate(_SMS, [destination.new_address["phoneNumber"], timeout_ms]):
            raise CartError(f"The SMS code to add {destination.label} to your Shufersal account wasn't entered")
        added = self._post("/checkout/address/add", destination.new_address)
        try:
            return json.loads(added)["id"]
        except (ValueError, KeyError, TypeError):
            raise CartError(f"Shufersal didn't save the address {destination.label}")

    def select_address(self, address_id: str, label: str) -> None:
        """Delivers this cart to a saved address; stock follows it."""
        self._post("/checkout/address/select-cart-address", {"addressCode": address_id})
        selected = self._get_json("/checkout/address/getSelectedAddress") or {}
        if selected.get("id") != address_id:
            raise AddressError(f"Shufersal didn't switch the cart to {label}")

    def fill(self, items: List[CartItem], address: str, clear: bool = False) -> FillReport:
        """Adds every item, and reports what the cart took. Stock was checked
        before optimizing (src/stock/); reading the cart back is the last safety
        check. With `clear`, the lines already in the cart are removed first."""
        report = FillReport(address=address)
        existing = self.lines()
        described = [{"site_code": l.code, "name": l.name, "site_quantity": l.quantity,
                      "in_stock": l.in_stock and bool(l.price)} for l in existing]
        if clear and existing:
            existing = self.clear(existing)
            report.cleared = [d for d in described if d["site_code"] not in {l.code for l in existing}]
        report.existing = [d for d in described if d["site_code"] in {l.code for l in existing}]
        before = {line.code: line.quantity for line in existing}
        wanted = _by_code(items)
        for code, item in wanted.items():
            # Adding sets the line's quantity, so a product already in the cart gets ours on top.
            self.add(code, before.get(code, 0) + item["quantity"])

        lines = {line.code: line for line in self.lines()}
        for code, item in wanted.items():
            line = lines.get(code)
            if line is None or not line.in_stock or not line.price:
                # Out of the cart's total, so out of the list.
                report.removed.append({**item, "reason": "out of stock at this address"})
                continue
            quantity = line.quantity - before.get(code, 0)
            notes = []
            if abs(quantity - item["quantity"]) > 1e-9:
                notes.append(f"the cart holds {quantity:g}, not {item['quantity']:g}")
            if abs(line.price - item["cost"]) >= 0.01 and code not in before:
                # Typically a deal the cart only applies at checkout, or only to club members.
                notes.append(f"the cart charges {line.price:.2f}, not {item['cost']:.2f}")
            report.added.append({**item, "site_code": code, "site_quantity": quantity,
                                 "site_cost": line.price, "notes": notes})
        return report

    def _search(self, path: str, name: str) -> List[Dict[str, Any]]:
        # The site matches a prefix of its own spelling, so the full name can
        # find nothing (word order, abbreviations, a name the site cut short, a
        # typo). Then each word is searched, dropping its last letters until it
        # finds something ("כהנ" -> "כה"), so the names a typo is closest to
        # are among the candidates.
        found = self._get_json(f"{path}/{quote(name)}")
        if found:
            return found
        merged: Dict[str, Dict[str, Any]] = {}
        for word in _words(name):
            for end in range(len(word), 1, -1):
                hits = self._get_json(f"{path}/{quote(word[:end])}")
                if hits:
                    for candidate in hits:
                        merged.setdefault(candidate["code"], candidate)
                    break
        return list(merged.values())

    def clear(self, lines: List[CartLine]) -> List[CartLine]:
        """Removes `lines` one by one, as the site's own delete button does (its
        "empty cart" button doesn't keep the cart empty). Returns the lines still
        in the cart afterwards."""
        # Last entry first, so the entry numbers of the ones left don't shift.
        for line in sorted(lines, key=lambda l: l.entry_number, reverse=True):
            self._post_form(f"/cart/update?entryNumber={line.entry_number}&qty=0", "quantity=0")
        return self.lines()

    def sells(self, code: str) -> bool:
        return self._get(f"/assortment/test/{quote(code)}").strip() == "true"

    def add(self, code: str, quantity: float) -> None:
        # sellingMethod None lets the site use the product's own (unit, package or weight).
        self._post("/cart/add", {"productCodePost": code, "productCode": code, "sellingMethod": None,
                                 "qty": quantity, "frontQuantity": quantity, "comment": "", "affiliateCode": ""})

    def lines(self) -> List[CartLine]:
        return parse_cart(self._get("/cart/load"))

    def _get(self, path: str) -> str:
        status, body = self._page.evaluate(_GET, path)
        if status != 200:
            raise CartError(f"Shufersal answered {status} to GET {path}")
        return body

    def _get_json(self, path: str):
        try:
            return json.loads(self._get(path))
        except ValueError:
            raise CartError(f"Shufersal sent something other than JSON for GET {path}")

    def _post(self, path: str, body: dict) -> str:
        return self._check("POST", path, *self._page.evaluate(_POST, [path, body]))

    def _post_form(self, path: str, body: str) -> str:
        return self._check("POST", path, *self._page.evaluate(_POST_FORM, [path, body]))

    @staticmethod
    def _check(method: str, path: str, status: int, text: str) -> str:
        if not 200 <= status < 300:
            raise CartError(f"Shufersal answered {status} to {method} {path}")
        return text


def _by_code(items: List[CartItem]) -> Dict[str, Dict[str, Any]]:
    """Items merged by site code: two basket lines can pick the same product."""
    merged: Dict[str, Dict[str, Any]] = {}
    for item in items:
        code = site_code(item.barcode)
        if code in merged:
            merged[code]["quantity"] += item.quantity
            merged[code]["cost"] = round(merged[code]["cost"] + item.cost, 2)
        else:
            merged[code] = {"barcode": item.barcode, "name": item.name, "quantity": item.quantity,
                            "quantity_unit": item.quantity_unit, "cost": item.cost}
    return merged
