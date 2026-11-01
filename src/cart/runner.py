"""
Puts the optimizer's result into the chains' online carts, in two steps:

    handoffs = fill_carts(result, address)   # a hidden browser fills a guest cart per chain;
                                              # each chain in `result` gains a "cart" report
    open_checkout(handoffs, minutes)          # a visible window per cart, where the shopper
                                              # logs in and pays

The guest cart lives on the chain's server, keyed by the hidden browser's
cookies, so the visible window gets those cookies and opens on the same cart.
After the shopper logs in, the window's cart is read once more, since stock can
differ for the address saved in their account.

Only Shufersal has an adapter so far; other chains are reported as unsupported.
"""
import sys
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

from src.cart.base import AddressError, CartError, cart_items
from src.cart.shufersal import CART_URL, ShufersalCart, parse_cart
from src.chains import LABELS_BY_CHAIN_ID
from src.config import AddressSettings

ADAPTERS = {"Shufersal": ShufersalCart}
CHECKOUT_URLS = {"Shufersal": CART_URL}

_LOGGED_IN = "() => !!(window.miglog && miglog.account && miglog.account.anonymous === false)"
_LOAD_CART = "async () => (await fetch(ACC.config.encodedContextPath + '/cart/load')).text()"


@dataclass
class Handoff:
    chain_label: str
    chain_name: str
    url: str
    # Playwright storage state (cookies) of the browser that filled the cart.
    storage_state: Dict[str, Any]
    # Site codes and names of the items put in the cart, to check after login.
    items: Dict[str, str]


def fill_carts(result: Dict[str, Any], address: AddressSettings) -> List[Handoff]:
    """Fills a guest cart for each chain of an optimizer result. An address the
    site doesn't know raises AddressError; other failures are reported in the
    chain's "cart" entry."""
    handoffs = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            for chain in result.get("chains", []):
                label = LABELS_BY_CHAIN_ID.get(chain["chain_id"], chain["chain_id"])
                adapter = ADAPTERS.get(label)
                if adapter is None:
                    chain["cart"] = {"status": "unsupported", "message": f"Filling {label}'s cart isn't supported yet"}
                    continue
                context = browser.new_context(locale="he-IL")
                try:
                    report = adapter.open(context).fill(cart_items(chain), address)
                    chain["cart"] = report.as_dict()
                    if report.added:
                        handoffs.append(Handoff(
                            chain_label=label, chain_name=chain["chain_name"], url=CHECKOUT_URLS[label],
                            storage_state=context.storage_state(),
                            items={a["site_code"]: a["name"] for a in report.added},
                        ))
                except AddressError:
                    raise
                except (CartError, PlaywrightError) as error:
                    chain["cart"] = {"status": "error", "message": str(error)}
                finally:
                    context.close()
        finally:
            browser.close()
    return handoffs


def open_checkout(handoffs: List[Handoff], minutes: int,
                  notify: Optional[Callable[[str], None]] = None) -> None:
    """Opens a visible window on each filled cart and waits until the shopper
    closes them all, or `minutes` pass."""
    notify = notify or _to_stderr
    if not handoffs:
        return
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=False)
        try:
            windows = []
            for handoff in handoffs:
                context = browser.new_context(locale="he-IL", storage_state=handoff.storage_state, no_viewport=True)
                page = context.new_page()
                page.goto(handoff.url, wait_until="domcontentloaded", timeout=60_000)
                windows.append((handoff, page))
                notify(f"{handoff.chain_name}: your cart is open. Log in and check out there. If the site asks "
                       f"whether to add the items you added before logging in, choose \"כן, הוסיפו את הפריטים לסל\".")
            _wait_for_shopper(windows, minutes * 60_000, notify)
        finally:
            browser.close()


def _to_stderr(message: str) -> None:
    # UTF-8 regardless of the console's code page, as the CLI writes its JSON.
    sys.stderr.buffer.write((message + "\n").encode("utf-8"))
    sys.stderr.flush()


def _wait_for_shopper(windows, timeout_ms: int, notify: Callable[[str], None]) -> None:
    checked = set()
    waited = 0
    while waited < timeout_ms:
        open_windows = [(h, p) for h, p in windows if not p.is_closed()]
        if not open_windows:
            return
        for handoff, page in open_windows:
            if handoff.chain_label in checked:
                continue
            try:
                if page.evaluate(_LOGGED_IN):
                    page.wait_for_timeout(3000)
                    checked.add(handoff.chain_label)
                    _report_after_login(handoff, parse_cart(page.evaluate(_LOAD_CART)), notify)
            except PlaywrightError:
                # The page is navigating or was closed; try again on the next round.
                pass
        try:
            open_windows[0][1].wait_for_timeout(2000)
        except PlaywrightError:
            pass
        waited += 2000
    notify(f"The checkout window closes after {timeout_ms // 60_000} minutes.")


def _report_after_login(handoff: Handoff, lines, notify: Callable[[str], None]) -> None:
    by_code = {line.code: line for line in lines}
    out = [name for code, name in handoff.items.items()
           if code in by_code and (not by_code[code].in_stock or not by_code[code].price)]
    if out:
        notify(f"{handoff.chain_name}: for the address in your account these are out of stock: {', '.join(out)}")
    else:
        notify(f"{handoff.chain_name}: logged in; everything we added is in stock for your account's address.")
