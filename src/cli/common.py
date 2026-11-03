"""What the command-line entry points share: reading a basket file, the
delivery address flags, JSON output and failing with exit code 2."""
import json
import sys
from pathlib import Path
from typing import Any, List, NoReturn, Optional

import typer
from pydantic import TypeAdapter, ValidationError

from src.config import AddressSettings, settings
from src.optimizer.basket import BasketLine

LINES = TypeAdapter(List[BasketLine])


def address_from(city: Optional[str], street: Optional[str], number: Optional[str], needed_for: str) -> AddressSettings:
    """The address given by --city, --street and --house-number, else cart.address in config.json."""
    given = [city, street, number]
    if any(given) and not all(given):
        fail("Give all of --city, --street and --house-number, or none (to use cart.address in config.json).")
    if city and street and number:
        return AddressSettings(city=city, street=street, number=number)
    if settings.cart.address is None:
        fail(f"{needed_for} needs a delivery address: set cart.address in config.json, "
             "or give --city, --street and --house-number.")
    return settings.cart.address


def read_basket(path: Path) -> List[BasketLine]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        fail(f"Can't read {path}: {error}")
    except json.JSONDecodeError as error:
        fail(f"{path} is not valid JSON: {error}")
    try:
        lines = LINES.validate_python(raw)
    except ValidationError as error:
        fail(f"{path} has invalid basket lines:\n{error}")
    if not lines:
        fail(f"{path} has no basket lines.")
    return lines


def basket_json(lines: List[BasketLine]) -> List[dict]:
    """Basket lines as a basket file holds them: unset fields left out."""
    out = []
    for line in lines:
        data = line.model_dump(exclude_none=True)
        if not data.get("unavailable"):
            data.pop("unavailable", None)
        out.append(data)
    return out


def write_json(data: Any) -> None:
    # UTF-8 regardless of the console's code page, so Hebrew names survive redirection.
    sys.stdout.buffer.write((json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    sys.stdout.flush()


def fail(message: str) -> NoReturn:
    print(message, file=sys.stderr)
    raise typer.Exit(2)
