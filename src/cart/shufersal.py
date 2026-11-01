"""
Fills a guest cart on shufersal.co.il.

The site keeps a guest's cart on its server, keyed by the `miglog-cart` cookie,
so a cart filled in a hidden browser can be handed to a visible one (see
src/cart/runner.py). When the shopper logs in there, the site offers to add
the guest cart's items to their account's cart.

Every request is sent from inside a page of the site, with the page's own
CSRF token and cookies, the way the site's scripts send them:
    GET  /assortment/cities/<name>                 -> [{code, name}]
    GET  /assortment/streets/<city code>/<prefix>  -> [{code, name}]
    POST /assortment/setAddress?city=&street=&streetNumber=
    GET  /assortment/test/<code>                   -> whether the address's store sells it
    POST /cart/add                                 {productCode, qty, ...}
    GET  /cart/load                                -> the cart, as HTML
Stock depends on the delivery address (stores differ by zone, even within a
city), so the address is set before anything is added.

Site product codes are "P_" + the barcode, with Shufersal's own 7290000 prefix
and the zeros after it dropped: 7290000060880 -> P_60880,
shufersal_7290000000022 -> P_22.
"""
import json
import re
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from src.cart.base import AddressError, CartError, CartItem, CartLine, FillReport
from src.chains import CHAINS
from src.config import AddressSettings

HOME_URL = "https://www.shufersal.co.il/online/he/"
CART_URL = HOME_URL + "cart/cartsummary"
CART_COOKIE = "miglog-cart"

_TIMEOUT_MS = 60_000
_OWN_PREFIX = "7290000"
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

# Street names the shopper may write in full that the site abbreviates or omits.
_STREET_WORDS = {"שדרות": "שד", "שד'": "שד", "רחוב": "", "רח'": "", "רח": ""}


def site_code(barcode: str) -> str:
    code = barcode[len(_SLUG_PREFIX):] if barcode.startswith(_SLUG_PREFIX) else barcode
    if code.startswith(_OWN_PREFIX):
        code = code[len(_OWN_PREFIX):].lstrip("0") or "0"
    return "P_" + code


def pick(candidates: List[Dict[str, Any]], wanted: str, what: str) -> Dict[str, Any]:
    """The candidate named `wanted`: exactly, else with the same words in any
    order ("יעקב כהן" is filed as "כהן יעקב")."""
    target = _words(wanted)
    exact = [c for c in candidates if _words(c["name"]) == target]
    if not exact:
        exact = [c for c in candidates if sorted(_words(c["name"])) == sorted(target)]
    if exact:
        return exact[0]
    names = ", ".join(c["name"] for c in candidates) or "none"
    raise AddressError(f"Shufersal doesn't know the {what} \"{wanted}\" (closest: {names})")


def _words(name: str) -> List[str]:
    words = [_STREET_WORDS.get(w, w) for w in re.sub(r'["״׳.,-]', " ", name).split()]
    return [w for w in words if w]


def parse_cart(html: str) -> List[CartLine]:
    parser = _CartParser()
    parser.feed(html)
    parser.close()
    return parser.lines


class _CartParser(HTMLParser):
    """Each cart line is an <article data-product-code data-entry-qty> followed
    by its price (.miglog-prod-totalPrize). Out-of-stock lines carry the class
    miglog-cart-prod-notInStock. (Every line also has a hidden "out of stock"
    message, so the text says nothing.)"""

    def __init__(self):
        super().__init__()
        self.lines: List[CartLine] = []
        self._line: Optional[dict] = None
        self._in_price = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = (attrs.get("class") or "").split()
        if tag == "article" and "miglog-prod" in classes and attrs.get("data-product-code"):
            self._close_line()
            self._line = {"code": attrs["data-product-code"], "quantity": float(attrs.get("data-entry-qty") or 0),
                          "price": None, "in_stock": "miglog-cart-prod-notInStock" not in classes}
        elif self._line is not None and "miglog-prod-totalPrize" in classes:
            self._in_price = True

    def handle_data(self, data):
        if self._in_price and self._line is not None:
            match = re.search(r"\d+(?:\.\d+)?", data.replace(",", ""))
            if match:
                self._line["price"] = float(match.group())
                self._in_price = False

    def close(self):
        super().close()
        self._close_line()

    def _close_line(self):
        if self._line is not None:
            self.lines.append(CartLine(**self._line))
        self._line = None
        self._in_price = False


class ShufersalCart:
    """A guest cart, driven from a page of shufersal.co.il (Playwright, sync API)."""

    def __init__(self, page):
        self._page = page

    @classmethod
    def open(cls, context) -> "ShufersalCart":
        page = context.new_page()
        page.goto(HOME_URL, wait_until="domcontentloaded", timeout=_TIMEOUT_MS)
        page.wait_for_function("() => window.ACC && ACC.config && ACC.config.CSRFToken", timeout=_TIMEOUT_MS)
        return cls(page)

    def fill(self, items: List[CartItem], address: AddressSettings) -> FillReport:
        """Sets the address, adds every item its store sells, and reports what the cart took."""
        report = FillReport(cart_id="", address=self.set_address(address))
        wanted = _by_code(items)
        added = {}
        for code, item in wanted.items():
            if self.sells(code):
                self.add(code, item["quantity"])
                added[code] = item
            else:
                report.not_added.append(_entry(item, reason="not sold for delivery to this address"))

        lines = {line.code: line for line in self.lines()}
        for code, item in added.items():
            line = lines.get(code)
            if line is None:
                report.not_added.append(_entry(item, reason="the site didn't keep it in the cart"))
            elif not line.in_stock or not line.price:
                report.not_added.append(_entry(item, reason="out of stock at this address (left in the cart at 0)"))
            else:
                notes = []
                if abs(line.quantity - item["quantity"]) > 1e-9:
                    notes.append(f"the cart holds {line.quantity:g}, not {item['quantity']:g}")
                if abs(line.price - item["cost"]) >= 0.01:
                    # Typically a deal the cart doesn't show before login or checkout.
                    notes.append(f"the cart charges {line.price:.2f}, not {item['cost']:.2f}")
                report.added.append(_entry(item, site_code=code, site_quantity=line.quantity,
                                           site_cost=line.price, notes=notes))
        report.cart_id = self.cart_id()
        return report

    def set_address(self, address: AddressSettings) -> str:
        city = pick(self._get_json(f"/assortment/cities/{quote(address.city)}"), address.city, "city")
        street = pick(self._streets(city["code"], address.street), address.street, "street")
        answer = self._post(f"/assortment/setAddress?city={quote(city['code'])}&street={quote(street['code'])}"
                            f"&streetNumber={quote(address.number)}", {})
        if answer.strip() != "true":
            raise AddressError(f"Shufersal doesn't deliver to {street['name']} {address.number}, {city['name']}")
        return f"{street['name']} {address.number}, {city['name']}"

    def _streets(self, city_code: str, street: str) -> List[Dict[str, Any]]:
        # The site matches a prefix of its own spelling; when the full name finds
        # nothing (word order, abbreviations), search by its longest word.
        found = self._get_json(f"/assortment/streets/{quote(city_code)}/{quote(street)}")
        if not found:
            longest = max(_words(street), key=len, default=street)
            found = self._get_json(f"/assortment/streets/{quote(city_code)}/{quote(longest)}")
        return found

    def sells(self, code: str) -> bool:
        return self._get(f"/assortment/test/{quote(code)}").strip() == "true"

    def add(self, code: str, quantity: float) -> None:
        # sellingMethod None lets the site use the product's own (unit, package or weight).
        self._post("/cart/add", {"productCodePost": code, "productCode": code, "sellingMethod": None,
                                 "qty": quantity, "frontQuantity": quantity, "comment": "", "affiliateCode": ""})

    def lines(self) -> List[CartLine]:
        return parse_cart(self._get("/cart/load"))

    def cart_id(self) -> str:
        cookie = next((c for c in self._page.context.cookies() if c["name"] == CART_COOKIE), None)
        if cookie is None:
            raise CartError("Shufersal didn't create a cart")
        return cookie["value"]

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
        status, text = self._page.evaluate(_POST, [path, body])
        if status != 200:
            raise CartError(f"Shufersal answered {status} to POST {path}")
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


def _entry(item: Dict[str, Any], **extra) -> Dict[str, Any]:
    return {**item, **extra}
