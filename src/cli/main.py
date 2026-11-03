"""
The command line: a shopping basket in, the cheapest split across the chains
out, as JSON on stdout. Diagnostics and errors go to stderr.

    python -m src.cli.main --basket basket.json

The basket file is a JSON list of basket lines (src/optimizer/basket.py), the
format the free-text layer will produce:

    [{"kind": "weighed",  "item": "עגבניות", "barcodes": ["rami_levy_100"], "kg": 1.5},
     {"kind": "packaged", "item": "חלב 3%", "category": "milk_3pct", "pack_size": 1, "unit": "ליטר", "count": 2},
     {"kind": "counted",  "item": "ביצים L", "barcodes": ["7290000000001"], "count": 2}]

--list (free text) needs the free-text layer, which doesn't exist yet.

--fill-cart first checks stock at the delivery address (src/stock/): products a
chain doesn't deliver there are skipped at that chain, and the result gets a
"stock" report. It then fills the shopper's own online cart at each chain with
its part of the result (src/cart/; Shufersal only for now), adds a "cart"
report to each chain, and opens each cart on its summary page, where the
shopper checks it, picks a delivery hour and pays. It needs a delivery address:
cart.address in config.json, or --city, --street and --house-number.
--clear-cart first removes the lines already in the cart; without it they're
kept and listed.
"""
from pathlib import Path
from typing import Optional

import typer

from src.cart import runner
from src.cart.base import AddressError
from src.cart.interact import to_stderr
from src.cli.common import address_from, fail, read_basket, write_json
from src.config import settings
from src.db.database import DatabaseManager
from src.optimizer.core import optimize
from src.optimizer.offers import build_offers
from src.stock.checker import check_stock

app = typer.Typer(add_completion=False)


@app.command()
def main(
    basket: Optional[Path] = typer.Option(
        None, "--basket", help="A JSON file with the basket lines (see src/optimizer/basket.py)."
    ),
    grocery_list: Optional[str] = typer.Option(
        None, "--list", help="Comma-separated free-text grocery items (needs the free-text layer; not available yet)."
    ),
    db_path: Optional[Path] = typer.Option(
        None, "--db", help="The SQLite database (default: database.path in config.json)."
    ),
    fill_cart: bool = typer.Option(
        False, "--fill-cart", help="Fill the chains' online carts and open them for checkout (Shufersal only for now)."
    ),
    city: Optional[str] = typer.Option(None, "--city", help="Delivery city (default: cart.address in config.json)."),
    street: Optional[str] = typer.Option(None, "--street", help="Delivery street."),
    house_number: Optional[str] = typer.Option(None, "--house-number", help="Delivery house number."),
    clear_cart: bool = typer.Option(
        False, "--clear-cart", help="With --fill-cart: first remove the lines already in your cart."
    ),
) -> None:
    if (basket is None) == (grocery_list is None):
        fail("Give exactly one of --basket or --list.")
    if clear_cart and not fill_cart:
        fail("--clear-cart only works with --fill-cart.")
    if grocery_list is not None:
        fail("--list needs the free-text layer, which isn't built yet. Use --basket with basket lines.")
    address = address_from(city, street, house_number, "--fill-cart") if fill_cart else None

    lines = read_basket(basket)  # type: ignore[arg-type]  # not None: checked above
    path = db_path or settings.database.db_path
    if not Path(path).exists():
        fail(f"No database at {path}. Run the data pipeline first: python -m src.pipeline.updater")

    stock = None
    with DatabaseManager(path) as db:
        if not db.synced_branches():
            fail(f"The database at {path} has no prices. Run the data pipeline first: python -m src.pipeline.updater")
        if address is not None:
            try:
                lines, stock = check_stock(db, lines, address)
            except AddressError as error:
                fail(str(error))
            for message in stock.summary_lines():
                to_stderr(message)
        result = optimize(build_offers(db, lines))
    if stock is not None:
        result["stock"] = stock.as_dict()

    handoffs = []
    if address is not None and result["status"] != "error":
        try:
            handoffs = runner.fill_carts(result, address, clear=clear_cart,
                                         confirmed=stock.confirmed_addresses() if stock else ())
        except AddressError as error:
            fail(str(error))
        runner.summarize(result)
    write_json(result)
    runner.open_checkout(handoffs, settings.cart.checkout_window_minutes)
    if result["status"] == "error":
        raise typer.Exit(1)


if __name__ == "__main__":
    app()
