"""
Puts the optimizer's result into the shopper's own online carts:

    handoffs = fill_carts(result, address)   # per chain: log in (saved session), deliver
                                              # to `address`, fill the cart; products that
                                              # can't be bought there leave `result`
    summarize(result)                         # what's in each cart, and what was removed
    open_checkout(handoffs, minutes)          # a window per cart, on its summary: the shopper
                                              # checks it, picks a delivery hour and pays

Each chain's login session (cookies, never a password) is kept under
cart.session_directory, so the shopper logs in once. A window opens only when
the shopper is needed: to log in when there's no valid session, and to type the
SMS code a chain sends before a new address is saved to the account.

Only Shufersal has an adapter so far; other chains are reported as unsupported.
"""
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

from src.cart.base import AddressError, CartError, cart_items, remove_products
from src.cart.shufersal import ShufersalCart
from src.chains import LABELS_BY_CHAIN_ID
from src.config import AddressSettings, settings

ADAPTERS = {"Shufersal": ShufersalCart}

Notify = Callable[[str], None]
# Asks the shopper a yes/no question.
Confirm = Callable[[str], bool]


@dataclass
class Handoff:
    chain_name: str
    url: str
    # The chain's saved login session (Playwright storage state).
    session: Path


def fill_carts(result: Dict[str, Any], address: AddressSettings, clear: bool = False,
               notify: Optional[Notify] = None, confirm: Optional[Confirm] = None) -> List[Handoff]:
    """Fills the account's cart of each chain of an optimizer result, after
    removing the lines already in it if `clear`. An address the site doesn't
    know, or a closest match the shopper doesn't confirm, raises AddressError;
    other failures are reported in the chain's "cart" entry."""
    notify = notify or _to_stderr
    confirm = confirm or _ask
    wait_ms = settings.cart.checkout_window_minutes * 60_000
    handoffs = []
    with sync_playwright() as playwright:
        for chain in result.get("chains", []):
            label = LABELS_BY_CHAIN_ID.get(chain["chain_id"]) or chain["chain_id"]
            adapter = ADAPTERS.get(label)
            if adapter is None:
                chain["cart"] = {"status": "unsupported", "message": f"Filling {label}'s cart isn't supported yet"}
                continue
            session = settings.cart.session_path / f"{label}.json"
            try:
                _log_in(playwright, adapter, session, chain["chain_name"], wait_ms, notify)
                with _cart(playwright, adapter, session, headless=True) as cart:
                    destination = cart.find_address(address)
                _confirm_address(destination, chain["chain_name"], confirm)
                address_id = destination.saved_id
                if address_id is None:
                    notify(f"{chain['chain_name']}: adding {destination.label} to your account. "
                           f"Type the code {chain['chain_name']} texts you in the window that opens.")
                    with _cart(playwright, adapter, session, headless=False) as cart:
                        address_id = cart.add_address(destination, wait_ms)
                with _cart(playwright, adapter, session, headless=True) as cart:
                    cart.select_address(address_id, destination.label)
                    report = cart.fill(cart_items(chain), destination.label, clear=clear)
                report.address_notes = destination.notes
            except AddressError:
                raise
            except (CartError, PlaywrightError) as error:
                chain["cart"] = {"status": "error", "message": str(error)}
                continue
            chain["cart"] = report.as_dict()
            remove_products(result, chain, [r["barcode"] for r in report.removed])
            if report.added:
                handoffs.append(Handoff(chain["chain_name"], adapter.checkout_url, session))
    return handoffs


def summarize(result: Dict[str, Any], notify: Optional[Notify] = None) -> None:
    """Tells the shopper, before any checkout window opens, what each cart holds
    and what was taken off the list."""
    notify = notify or _to_stderr
    for chain in result.get("chains", []):
        cart = chain.get("cart")
        if cart is None:
            continue
        name = chain["chain_name"]
        if cart["status"] not in ("filled", "empty"):
            notify(f"{name}: {cart['message']}")
            continue
        notify(f"{name}: delivery to {cart['address']}.")
        for note in cart["address_notes"]:
            notify(f"  ! {note} (you confirmed it).")
        if cart["cleared"]:
            notify(f"  Removed the {len(cart['cleared'])} lines that were in your cart before this run:")
            for line in cart["cleared"]:
                notify(f"    {line['name'] or line['site_code']} x{line['site_quantity']:g}")
        if cart["existing"]:
            notify(f"  Your cart already had {len(cart['existing'])} lines before this run. "
                   f"They're left as they are, so they'll be ordered too"
                   f"{'' if cart['cleared'] else ' (--clear-cart removes them)'}:")
            for line in cart["existing"]:
                stock = "" if line["in_stock"] else " (out of stock here: it won't be delivered)"
                notify(f"    {line['name'] or line['site_code']} x{line['site_quantity']:g}{stock}")
        fee = chain.get("delivery_fee") or 0
        delivery = f"₪{fee:.2f} delivery" if fee else "free delivery"
        notify(f"  Added {len(cart['added'])} products, ₪{cart['site_subtotal']:.2f} at the site's prices + {delivery} "
               f"= ₪{cart['site_subtotal'] + fee:.2f} (the site may apply more deals at checkout).")
        for removed in cart["removed"]:
            notify(f"  Removed from the list: {removed['name']} ({removed['reason']}).")
        for added in cart["added"]:
            for note in added["notes"]:
                notify(f"  {added['name']}: {note}.")


def open_checkout(handoffs: List[Handoff], minutes: int, notify: Optional[Notify] = None) -> None:
    """Opens a window on each filled cart's checkout, and waits until the
    shopper closes them all, or `minutes` pass."""
    notify = notify or _to_stderr
    if not handoffs:
        return
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=False)
        try:
            windows = []
            for handoff in handoffs:
                context = browser.new_context(locale="he-IL", storage_state=str(handoff.session), no_viewport=True)
                page = context.new_page()
                page.goto(handoff.url, wait_until="domcontentloaded", timeout=60_000)
                windows.append((handoff, context, page))
                notify(f"{handoff.chain_name}: your cart is open. Check it, pick a delivery hour and pay.")
            waited = 0
            while waited < minutes * 60_000 and any(not page.is_closed() for _, _, page in windows):
                _pause(windows)
                waited += 2000
            for handoff, context, _ in windows:
                # Keep the cookies the site refreshed, so the session lasts.
                context.storage_state(path=str(handoff.session))
        finally:
            browser.close()


def _confirm_address(destination, chain_name: str, confirm: Confirm) -> None:
    """An address inferred from one the site doesn't know is used only if the shopper says so."""
    if destination.notes and not confirm(
            f"{chain_name}: {'; '.join(destination.notes)}. Deliver to {destination.label}? [y/N] "):
        raise AddressError(f"Delivery to {destination.label} wasn't confirmed")


def _log_in(playwright, adapter, session: Path, chain_name: str, wait_ms: int, notify: Notify) -> None:
    """Makes sure `session` holds a logged-in session, opening a login window if it doesn't."""
    if session.exists():
        with _cart(playwright, adapter, session, headless=True) as cart:
            if cart.logged_in():
                return
    notify(f"{chain_name}: log in in the window that opens. This is needed once; "
           f"the session is kept in {session}.")
    browser = playwright.chromium.launch(headless=False)
    try:
        context = browser.new_context(locale="he-IL", no_viewport=True)
        cart = adapter.open(context, adapter.login_url)
        waited = 0
        while not _safely(cart.logged_in):
            if waited >= wait_ms:
                raise CartError(f"You didn't log in to {chain_name}")
            cart.wait(2000)
            waited += 2000
        session.parent.mkdir(parents=True, exist_ok=True)
        context.storage_state(path=str(session))
    finally:
        browser.close()


@contextmanager
def _cart(playwright, adapter, session: Path, headless: bool) -> Iterator[Any]:
    """The chain's cart in a browser logged in with `session`, which is saved
    again on the way out."""
    browser = playwright.chromium.launch(headless=headless)
    try:
        context = browser.new_context(locale="he-IL", storage_state=str(session), no_viewport=not headless)
        yield adapter.open(context)
        context.storage_state(path=str(session))
    finally:
        browser.close()


def _safely(check: Callable[[], bool]) -> bool:
    # A page that is navigating (as the login form does) can't be asked anything yet.
    try:
        return check()
    except PlaywrightError as error:
        if "closed" in str(error).lower():
            raise
        return False


def _pause(windows) -> None:
    for _, _, page in windows:
        if not page.is_closed():
            try:
                page.wait_for_timeout(2000)
                return
            except PlaywrightError:
                pass


def _ask(question: str) -> bool:
    # On stderr, since stdout carries the JSON result. No answer (or no
    # terminal) means no.
    sys.stderr.buffer.write(question.encode("utf-8"))
    sys.stderr.flush()
    answer = sys.stdin.readline().strip().lower()
    return answer in ("y", "yes", "כ", "כן")


def _to_stderr(message: str) -> None:
    # UTF-8 regardless of the console's code page, as the CLI writes its JSON.
    sys.stderr.buffer.write((message + "\n").encode("utf-8"))
    sys.stderr.flush()
