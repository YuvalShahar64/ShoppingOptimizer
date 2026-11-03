"""
Checks a basket's products against the store delivering to an address:

    python -m src.stock --basket basket.json --city "באר שבע" --street "יעקב כהן" --house-number 1 > checked.json

stdout gets the checked basket, a valid --basket file for src.cli.main: each
line marks the products a chain doesn't deliver there (`unavailable`). The
report goes to stderr, and as JSON to --report if given. Without the address
flags, cart.address in config.json is used.
"""
import json
from pathlib import Path
from typing import Optional

import typer

from src.cart.base import AddressError
from src.cart.interact import to_stderr
from src.cli.common import address_from, basket_json, fail, read_basket, write_json
from src.config import settings
from src.db.database import DatabaseManager
from src.stock.checker import check_stock

app = typer.Typer(add_completion=False)


@app.command()
def main(
    basket: Path = typer.Option(..., "--basket", help="A JSON file with the basket lines (see src/optimizer/basket.py)."),
    city: Optional[str] = typer.Option(None, "--city", help="Delivery city (default: cart.address in config.json)."),
    street: Optional[str] = typer.Option(None, "--street", help="Delivery street."),
    house_number: Optional[str] = typer.Option(None, "--house-number", help="Delivery house number."),
    db_path: Optional[Path] = typer.Option(
        None, "--db", help="The SQLite database (default: database.path in config.json)."
    ),
    report_path: Optional[Path] = typer.Option(None, "--report", help="Also write the stock report here, as JSON."),
) -> None:
    address = address_from(city, street, house_number, "The stock check")
    lines = read_basket(basket)
    path = db_path or settings.database.db_path
    if not Path(path).exists():
        fail(f"No database at {path}. Run the data pipeline first: python -m src.pipeline.updater")

    with DatabaseManager(path) as db:
        try:
            lines, report = check_stock(db, lines, address)
        except AddressError as error:
            fail(str(error))
    for message in report.summary_lines():
        to_stderr(message)
    if report_path is not None:
        report_path.write_text(json.dumps(report.as_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    write_json(basket_json(lines))


if __name__ == "__main__":
    app()
