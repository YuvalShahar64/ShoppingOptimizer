"""
Marks the basket products a chain can't deliver to the shopper's address,
before optimizing:

    lines, report = check_stock(db, lines, address)

A chain's online price file covers the whole chain, but an address is served
by one store that carries only part of it. Each line gets `unavailable`
(chain_id -> barcodes), so the optimizer skips those products at that chain
only and can pick another product or chain. A line with nothing left at any
chain is kept, fully marked: the optimizer reports it as not_in_stock.

A chain is asked only about the barcodes it lists, as a guest (no login), and
only about those not asked yet today for the same address: answers are cached
per chain under stock.cache_directory. Chains without a checker are reported
as unchecked and their products stay available.
"""
import datetime
import json
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Set, Tuple

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

from src.cart.base import AddressError, CartError
from src.cart.interact import Confirm, ask, confirm_address
from src.cart.shufersal import ShufersalCart
from src.chains import LABELS_BY_CHAIN_ID
from src.config import AddressSettings, settings
from src.db.database import DatabaseManager
from src.optimizer.basket import BasketLine

CHECKERS = {"Shufersal": ShufersalCart}


@dataclass
class ChainStock:
    chain_id: str
    chain_name: str
    # "checked", "unchecked" (no checker for the chain yet) or "error".
    status: str
    address: str = ""
    # How the address was inferred from a misspelled one, as the shopper confirmed.
    address_notes: List[str] = field(default_factory=list)
    # How many of the basket's products the chain was asked about.
    asked: int = 0
    # The products it doesn't deliver to the address: barcode, name and the basket items they serve.
    unavailable: List[Dict[str, Any]] = field(default_factory=list)
    message: str = ""


@dataclass
class StockReport:
    chains: List[ChainStock] = field(default_factory=list)
    # Basket items no chain can deliver to the address.
    not_in_stock: List[str] = field(default_factory=list)

    def confirmed_addresses(self) -> Set[str]:
        """Inferred addresses the shopper confirmed, so cart filling doesn't ask again."""
        return {c.address for c in self.chains if c.address_notes}

    def as_dict(self) -> Dict[str, Any]:
        return {"chains": [asdict(c) for c in self.chains], "not_in_stock": self.not_in_stock}

    def summary_lines(self) -> List[str]:
        lines = []
        for chain in self.chains:
            if chain.status == "unchecked":
                lines.append(f"{chain.chain_name}: stock not checked (no checker for it yet); its products are kept.")
            elif chain.status == "error":
                lines.append(f"{chain.chain_name}: the stock check failed ({chain.message}); its products are kept.")
            else:
                lines.append(f"{chain.chain_name}: stock for delivery to {chain.address}: "
                             f"{len(chain.unavailable)} of {chain.asked} products aren't sold there.")
                for note in chain.address_notes:
                    lines.append(f"  ! {note} (you confirmed it).")
                for product in chain.unavailable:
                    lines.append(f"  Not sold there: {product['name']} (for {', '.join(product['items'])}).")
        if self.not_in_stock:
            lines.append(f"No chain delivers these to your address: {', '.join(self.not_in_stock)}.")
        return lines


def check_stock(db: DatabaseManager, lines: List[BasketLine], address: AddressSettings,
                confirm: Optional[Confirm] = None,
                today: Optional[datetime.date] = None) -> Tuple[List[BasketLine], StockReport]:
    """The basket with each line's products a chain can't deliver to `address`
    marked as unavailable there, and the report. An address the site doesn't
    know, or a closest match the shopper doesn't confirm, raises AddressError."""
    confirm = confirm or ask
    today = today or datetime.date.today()
    barcodes = sorted({b for line in lines for b in (line.barcodes or [])})
    chain_names = {row["chain_id"]: row["chain_name"] for row in db.synced_branches()}
    listed: Dict[str, Dict[str, str]] = {}  # chain_id -> barcode -> product name
    for row in db.listings(barcodes):
        listed.setdefault(row["chain_id"], {})[row["barcode"]] = row["name"]

    report = StockReport()
    missing: Dict[str, Set[str]] = {}
    for chain_id in sorted(listed):
        label = LABELS_BY_CHAIN_ID.get(chain_id) or chain_id
        chain_name = chain_names.get(chain_id, label)
        checker = CHECKERS.get(label)
        if checker is None:
            report.chains.append(ChainStock(chain_id, chain_name, "unchecked"))
            continue
        try:
            where, notes, answers = _ask_chain(checker, label, chain_name, sorted(listed[chain_id]),
                                               address, confirm, today)
        except AddressError:
            raise
        except (CartError, PlaywrightError) as error:
            report.chains.append(ChainStock(chain_id, chain_name, "error", message=str(error)))
            continue
        missing[chain_id] = {b for b in listed[chain_id] if not answers[b]}
        report.chains.append(ChainStock(
            chain_id, chain_name, "checked", where, notes, asked=len(listed[chain_id]),
            unavailable=[{"barcode": b, "name": listed[chain_id][b],
                          "items": [line.item for line in lines if b in (line.barcodes or [])]}
                         for b in sorted(missing[chain_id])],
        ))

    checked = []
    for line in lines:
        if not line.barcodes:
            checked.append(line)
            continue
        own = set(line.barcodes)
        unavailable = {}
        for chain_id in sorted(set(line.unavailable) | set(missing)):
            codes = set(line.unavailable.get(chain_id, ())) | (missing.get(chain_id, set()) & own)
            if codes:
                unavailable[chain_id] = sorted(codes)
        sold_where = [(c, b) for c, codes in listed.items() for b in codes if b in own]
        if sold_where and all(b in unavailable.get(c, ()) for c, b in sold_where):
            report.not_in_stock.append(line.item)
        checked.append(line.model_copy(update={"unavailable": unavailable}))
    return checked, report


def _ask_chain(checker, label: str, chain_name: str, barcodes: List[str], address: AddressSettings,
               confirm: Confirm, today: datetime.date) -> Tuple[str, List[str], Dict[str, bool]]:
    """The address as the chain's site knows it, how it was inferred, and
    whether each barcode is sold there: today's cached answers for this
    address, plus the site's answers for the rest."""
    path = settings.stock.cache_path / f"{label}.json"
    key = f"{address.city}|{address.street}|{address.number}"
    cache = _load(path, today, key)
    if cache is not None:
        where, notes, answers = cache["address"], cache["address_notes"], dict(cache["answers"])
        confirm_address(chain_name, where, notes, confirm)
        todo = [b for b in barcodes if b not in answers]
        if todo:
            with _guest(checker) as site:
                site.set_zone(site.resolve_address(address))
                answers.update(site.sold(todo))
    else:
        with _guest(checker) as site:
            resolved = site.resolve_address(address)
            confirm_address(chain_name, resolved.label, resolved.notes, confirm)
            site.set_zone(resolved)
            where, notes, answers = resolved.label, resolved.notes, site.sold(barcodes)
    _save(path, {"date": today.isoformat(), "key": key, "address": where, "address_notes": notes,
                 "answers": answers})
    return where, notes, answers


def _load(path: Path, today: datetime.date, key: str) -> Optional[Dict[str, Any]]:
    try:
        cache = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if cache.get("date") != today.isoformat() or cache.get("key") != key:
        return None
    return cache


def _save(path: Path, cache: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")


@contextmanager
def _guest(checker) -> Iterator[Any]:
    """The chain's site in a hidden browser, not logged in."""
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            yield checker.open(browser.new_context(locale="he-IL"))
        finally:
            browser.close()
