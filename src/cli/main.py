"""
The command line: a shopping basket in, the cheapest split across the chains
out, as JSON on stdout. Diagnostics and errors go to stderr.

    python -m src.cli.main --basket basket.json

The basket file is a JSON list of basket lines (src/optimizer/basket.py), the
format the NLP layer will produce from free text:

    [{"kind": "weighed",  "item": "עגבניות", "barcodes": ["rami_levy_100"], "kg": 1.5},
     {"kind": "packaged", "item": "חלב 3%", "category": "milk_3pct", "pack_size": 1, "unit": "ליטר", "count": 2},
     {"kind": "counted",  "item": "ביצים L", "barcodes": ["7290000000001"], "count": 2}]

--list (free text) needs the NLP layer, which doesn't exist yet.

--fill-cart also fills the shopper's own online cart at each chain with its
part of the result (src/cart/; Shufersal only for now), delivered to the given
address, takes products that can't be bought there off the result, adds a
"cart" report to each chain, and opens each cart on its summary page, where the
shopper checks it, picks a delivery hour and pays. It needs a delivery address: cart.address in
config.json, or --city, --street and --house-number. --clear-cart first removes
the lines already in the cart; without it they're kept and listed.
"""
import json
import sys
from pathlib import Path
from typing import List, NoReturn, Optional

import typer
from pydantic import TypeAdapter, ValidationError

from src.cart import runner
from src.cart.base import AddressError
from src.config import AddressSettings, settings
from src.db.database import DatabaseManager
from src.optimizer.basket import BasketLine
from src.optimizer.core import optimize
from src.optimizer.offers import build_offers

app = typer.Typer(add_completion=False)

_LINES = TypeAdapter(List[BasketLine])


@app.command()
def main(
    basket: Optional[Path] = typer.Option(
        None, "--basket", help="A JSON file with the basket lines (see src/optimizer/basket.py)."
    ),
    grocery_list: Optional[str] = typer.Option(
        None, "--list", help="Comma-separated free-text grocery items (needs the NLP layer; not available yet)."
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
        _fail("Give exactly one of --basket or --list.")
    if clear_cart and not fill_cart:
        _fail("--clear-cart only works with --fill-cart.")
    if grocery_list is not None:
        _fail("--list needs the NLP layer, which isn't built yet. Use --basket with basket lines.")
    address = _address(city, street, house_number) if fill_cart else None

    lines = _read_basket(basket)  # type: ignore[arg-type]  # not None: checked above
    path = db_path or settings.database.db_path
    if not Path(path).exists():
        _fail(f"No database at {path}. Run the data pipeline first: python -m src.pipeline.updater")

    with DatabaseManager(path) as db:
        if not db.synced_branches():
            _fail(f"The database at {path} has no prices. Run the data pipeline first: python -m src.pipeline.updater")
        result = optimize(build_offers(db, lines))

    handoffs = []
    if address is not None and result["status"] != "error":
        try:
            handoffs = runner.fill_carts(result, address, clear=clear_cart)
        except AddressError as error:
            _fail(str(error))
        runner.summarize(result)
    _write_json(result)
    runner.open_checkout(handoffs, settings.cart.checkout_window_minutes)
    if result["status"] == "error":
        raise typer.Exit(1)


def _address(city: Optional[str], street: Optional[str], number: Optional[str]) -> AddressSettings:
    given = [city, street, number]
    if any(given) and not all(given):
        _fail("Give all of --city, --street and --house-number, or none (to use cart.address in config.json).")
    if all(given):
        return AddressSettings(city=city, street=street, number=number)
    if settings.cart.address is None:
        _fail("--fill-cart needs a delivery address: set cart.address in config.json, "
              "or give --city, --street and --house-number.")
    return settings.cart.address


def _read_basket(path: Path) -> List[BasketLine]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        _fail(f"Can't read {path}: {error}")
    except json.JSONDecodeError as error:
        _fail(f"{path} is not valid JSON: {error}")
    try:
        lines = _LINES.validate_python(raw)
    except ValidationError as error:
        _fail(f"{path} has invalid basket lines:\n{error}")
    if not lines:
        _fail(f"{path} has no basket lines.")
    return lines


def _write_json(result: dict) -> None:
    # UTF-8 regardless of the console's code page, so Hebrew names survive redirection.
    sys.stdout.buffer.write((json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    sys.stdout.flush()


def _fail(message: str) -> NoReturn:
    print(message, file=sys.stderr)
    raise typer.Exit(2)


if __name__ == "__main__":
    app()
