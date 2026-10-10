import asyncio
import datetime
import logging
import os
import re
import sys
from typing import List, Dict, Any, Optional

from il_supermarket_scarper import ScarpingTask, FileTypesFilters, DumpFolderNames
from il_supermarket_scarper.utils import _now as now_in_israel
from il_supermarket_parsers.parser_factory import ParserFactory
from il_supermarket_parsers.utils.loading_utils import DumpFile, file_name_to_components
from pydantic import ValidationError

from src.chains import CHAINS
from src.config import settings
from src.db.models import BranchModel, PriceRecordModel, ProductModel
from src.db.database import DatabaseManager, SnapshotTooSmallError
from src.pipeline.promotions import to_promotions
from src.units import to_base

logger = logging.getLogger(__name__)

# Tunable settings (target chains, keywords, output folder, days of price files)
# live in config.json. The constants below are facts about the published data
# and the packages, not settings. The supported chains are in src/chains.py.

# Full-snapshot files downloaded per online branch: prices and promotions.
SNAPSHOT_PREFIXES = ("PriceFull", "PromoFull")

# V1 location strategy: each chain is priced by its single online fulfillment
# branch. The Stores files mark it with StoreType 2 (online) or 3 (physical +
# online); the configured branch-name keywords are a fallback.
ONLINE_STORE_TYPES = {"2", "3"}

# Per the price-transparency regulations, ItemType 0 is a chain-internal code.
# Chains don't apply it consistently (Rami Levy lists produce such as tomatoes as
# ItemType 1 with code "100"), so weighed items, codes shorter than a GTIN-8 and
# GS1 restricted-circulation (in-store) EAN-13s starting with "2" count too.
INTERNAL_ITEM_TYPE = "0"
MIN_UNIVERSAL_BARCODE_LENGTH = 8

# Chains spell some tags differently: Rami Levy's online branch publishes
# <ItemNm> and <ManufacturerName> instead of <ItemName> and <ManufactureName>.
NAME_FIELDS = ["itemname", "itemnm", "manufactureritemdescription"]
MANUFACTURER_FIELDS = ["manufacturename", "manufacturername"]


class SupermarketDataPipeline:
    def __init__(self, output_dir: Optional[str] = None):
        self.output_dir = output_dir or str(settings.scraper.output_path)
        self.target_chains = list(settings.scraper.target_chains)
        unknown = [c for c in self.target_chains if c not in CHAINS]
        if unknown:
            raise ValueError(f"Unsupported target_chains {unknown}; supported: {list(CHAINS)}")

    def download_stores(self) -> List[str]:
        """
        Uses il-supermarket-scraper to download the 'Stores' XMLs for the target
        chains. Returns the newest Stores file per chain.
        """
        logger.info("Downloading stores data...")
        self._scrape([FileTypesFilters.STORE_FILE.name])
        return self.collect_latest_files()["stores"]

    def download_online_files(self, online_branches: List[Dict[str, Any]]) -> Dict[str, List[str]]:
        """
        Downloads the recent 'PriceFull' and 'PromoFull' XMLs of the online
        branches only. The scraper matches file_name_regex against the chains'
        file listings before downloading, so physical branches' and older files
        are never fetched. Returns the newest file of each kind per online
        branch ({"prices": [...], "promotions": [...]}), and deletes every other
        PriceFull and PromoFull file from disk.
        """
        logger.info("Downloading online branches' prices and promotions...")
        if not online_branches:
            return {"prices": [], "promotions": []}
        today = now_in_israel().date()
        dates = [today - datetime.timedelta(days=d) for d in range(settings.scraper.price_file_days)]
        self._scrape(
            [FileTypesFilters.PRICE_FULL_FILE.name, FileTypesFilters.PROMO_FULL_FILE.name],
            online_price_file_regex(online_branches, dates, prefixes=SNAPSHOT_PREFIXES),
        )
        latest = self.collect_latest_files(online_branches)
        self.delete_price_files_except(latest["prices"] + latest["promotions"])
        return {"prices": latest["prices"], "promotions": latest["promotions"]}

    def delete_price_files_except(self, keep: List[str]) -> None:
        """Deletes PriceFull and PromoFull files that are superseded or not from an online branch."""
        keep_paths = {os.path.normcase(os.path.abspath(p)) for p in keep}
        for chain in self.target_chains:
            folder = os.path.join(self.output_dir, _dump_folder(chain))
            if not os.path.isdir(folder):
                continue
            for file_name in os.listdir(folder):
                path = os.path.join(folder, file_name)
                if not file_name.lower().startswith(tuple(p.lower() for p in SNAPSHOT_PREFIXES)):
                    continue
                if os.path.normcase(os.path.abspath(path)) in keep_paths:
                    continue
                logger.debug("Deleting %s", path)
                os.remove(path)

    def collect_latest_files(self, online_branches: Optional[List[Dict[str, Any]]] = None) -> Dict[str, List[str]]:
        """
        Scans self.output_dir for the newest Stores file per chain and the newest
        PriceFull and PromoFull files per branch, restricted to `online_branches`
        when given.
        The scraper skips files it already has, so this also picks up files
        downloaded by earlier runs.
        """
        wanted = _branch_keys(online_branches) if online_branches is not None else None
        latest_stores: Dict[str, DumpFile] = {}
        latest_prices: Dict[tuple, DumpFile] = {}
        latest_promotions: Dict[tuple, DumpFile] = {}

        for chain in self.target_chains:
            folder = os.path.join(self.output_dir, _dump_folder(chain))
            if not os.path.isdir(folder):
                logger.warning("No data folder for %s at %s", chain, folder)
                continue

            for file_name in os.listdir(folder):
                try:
                    dump = file_name_to_components(folder, file_name)
                except (ValueError, IndexError):
                    logger.debug("Skipping unrecognized file %s", file_name)
                    continue

                if dump.detected_filetype == FileTypesFilters.STORE_FILE:
                    current = latest_stores.get(chain)
                    if current is None or dump.extracted_date > current.extracted_date:
                        latest_stores[chain] = dump
                elif dump.detected_filetype in (FileTypesFilters.PRICE_FULL_FILE, FileTypesFilters.PROMO_FULL_FILE):
                    key = _branch_key(dump.extracted_chain_id, dump.extracted_store_number)
                    if wanted is not None and key not in wanted:
                        continue
                    latest = latest_prices if dump.detected_filetype == FileTypesFilters.PRICE_FULL_FILE else latest_promotions
                    current = latest.get(key)
                    if current is None or dump.extracted_date > current.extracted_date:
                        latest[key] = dump

        return {
            "stores": sorted(d.get_full_path for d in latest_stores.values()),
            "prices": sorted(d.get_full_path for d in latest_prices.values()),
            "promotions": sorted(d.get_full_path for d in latest_promotions.values()),
        }

    def parse_stores(self, file_paths: List[str]) -> List[Dict[str, Any]]:
        """
        Uses il-supermarket-parser to parse the 'Stores' XMLs and returns ONLY
        the dedicated online branch of each chain, in our Database schema:
        {
            "chain_id": str,
            "chain_name": str,
            "branch_id": str,
            "branch_name": str,
            "city": str,
            "delivery_enabled": bool
        }
        """
        logger.info("Parsing stores data...")
        online_branches = []
        for path in file_paths:
            chain = self._chain_for_path(path)
            branch = select_online_branch(_read_rows(chain, path))
            if branch is None:
                logger.warning("No online branch found for %s in %s", chain, path)
                continue
            online_branches.append(store_row_to_record(branch))
        logger.info("Identified %d online branches", len(online_branches))
        return online_branches

    def parse_and_filter_prices(
        self, file_paths: List[str], online_branches: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """
        Uses il-supermarket-parser to parse the 'PricesFull' XMLs.
        Only files belonging to `online_branches` are parsed; others are skipped.
        Store brands (מותג פרטי) are kept and marked with is_private_label: a
        shopper asking for "milk" accepts any brand, so they compete like any
        other product unless the shopper names a specific brand.
        Items with chain-internal codes (ItemType 0, e.g. weighed produce) are
        kept with a chain-prefixed barcode (e.g. "rami_levy_1022788"); the NLP
        phase matches them by canonical category instead of barcode.
        Returns one dict per item, carrying both the product and price fields:
        {
            "barcode": str,
            "chain_id": str,
            "branch_id": str,
            "price": float,
            "name": str,
            "manufacturer": str,
            "is_private_label": bool,
            "is_universal_barcode": bool,
            "is_weighted": bool,
            "unit": str,
            "pack_size": float | None,
            "date": str (YYYY-MM-DD)
        }
        """
        logger.info("Parsing prices data...")
        # Price files may write the store id without padding ("39" for "039");
        # records take the id from the Stores file so prices join to branches.
        branch_ids = {_branch_key(b["chain_id"], b["branch_id"]): b["branch_id"] for b in online_branches}
        prices = []
        excluded = 0
        for path in file_paths:
            dump = file_name_to_components(os.path.dirname(path), os.path.basename(path))
            branch_id = branch_ids.get(_branch_key(dump.extracted_chain_id, dump.extracted_store_number))
            if branch_id is None:
                logger.debug("Skipping non-online price file %s", path)
                continue
            chain = self._chain_for_path(path)
            date = dump.extracted_date.strftime("%Y-%m-%d")
            for row in _read_rows(chain, path):
                record = price_row_to_record(row, chain, date)
                if record is None:
                    excluded += 1
                else:
                    record["branch_id"] = branch_id
                    prices.append(record)
        logger.info("Parsed %d prices, excluded %d", len(prices), excluded)
        return prices

    def run_pipeline(self, db: Optional[DatabaseManager] = None, download: bool = True) -> Dict[str, Any]:
        """
        Orchestrates the download, parse, validation and database sync.
        With download=False, the files already in self.output_dir are used.
        Price files are synced one branch at a time, so memory use is bounded
        by one file. Returns the online branches and, per branch id, its
        SyncResult or the error that stopped its sync.
        """
        if download:
            online_branches = self.parse_stores(self.download_stores())
            files = self.download_online_files(online_branches)
        else:
            online_branches = self.parse_stores(self.collect_latest_files()["stores"])
            files = self.collect_latest_files(online_branches)
        price_files = files["prices"]
        promotion_files = {_file_branch_key(path): path for path in files["promotions"]}

        branches = {
            _branch_key(b["chain_id"], b["branch_id"]): BranchModel.model_validate(b) for b in online_branches
        }
        owns_db = db is None
        db = db or DatabaseManager()
        synced: Dict[str, Any] = {}
        promotions_synced: Dict[str, Any] = {}
        try:
            db.upsert_branches(list(branches.values()))
            for path in price_files:
                dump = file_name_to_components(os.path.dirname(path), os.path.basename(path))
                branch = branches[_branch_key(dump.extracted_chain_id, dump.extracted_store_number)]
                _, products, prices = to_models([], self.parse_and_filter_prices([path], online_branches))
                try:
                    synced[branch.branch_id] = db.sync_branch(
                        branch, products, prices, dump.extracted_date.strftime("%Y-%m-%d")
                    )
                except SnapshotTooSmallError as error:
                    logger.error("Not syncing %s: %s", path, error)
                    synced[branch.branch_id] = error
                logger.info("%s: %s", branch.branch_name, synced[branch.branch_id])

                promotion_file = promotion_files.get(_branch_key(branch.chain_id, branch.branch_id))
                if promotion_file:
                    promotions_synced[branch.branch_id] = self._sync_promotions(
                        db, branch, promotion_file, {p.barcode for p in prices}
                    )
                    logger.info("%s promotions: %s", branch.branch_name, promotions_synced[branch.branch_id])
        finally:
            if owns_db:
                db.close()

        logger.info("Pipeline execution complete.")
        return {"online_branches": online_branches, "synced": synced, "promotions_synced": promotions_synced}

    def parse_promotions(self, path: str, branch: BranchModel, known_barcodes: set) -> tuple:
        """
        The deals in one branch's PromoFull file, and how many rows were skipped
        and why. Item codes are translated to our barcodes with the branch's
        current price list (chain-internal codes carry a chain prefix there).
        """
        chain = self._chain_for_path(path)
        slug = CHAINS[chain].slug

        def resolve(code: str) -> str:
            if code in known_barcodes:
                return code
            prefixed = f"{slug}_{code}"
            return prefixed if prefixed in known_barcodes else code

        snapshot_date = file_name_to_components(os.path.dirname(path), os.path.basename(path)).extracted_date
        return to_promotions(
            _read_rows(chain, path), chain, branch.chain_id, branch.branch_id,
            snapshot_date.strftime("%Y-%m-%d"), resolve,
        )

    def _sync_promotions(self, db: DatabaseManager, branch: BranchModel, path: str, known_barcodes: set):
        promotions, skipped = self.parse_promotions(path, branch, known_barcodes)
        if skipped:
            logger.info("%s: skipped promotions %s", branch.branch_name, skipped)
        snapshot_date = file_name_to_components(os.path.dirname(path), os.path.basename(path)).extracted_date
        try:
            return db.sync_branch_promotions(branch, promotions, snapshot_date.strftime("%Y-%m-%d"))
        except SnapshotTooSmallError as error:
            logger.error("Not syncing %s: %s", path, error)
            return error

    def _scrape(self, files_types: List[str], file_name_regex: Optional[str] = None) -> None:
        task = ScarpingTask(
            enabled_scrapers=[CHAINS[c].package_name for c in self.target_chains],
            files_types=files_types,
            file_name_regex=file_name_regex,
            multiprocessing=len(self.target_chains),
            output_configuration={"output_mode": "disk", "base_storage_path": self.output_dir},
            status_configuration={"database_type": "json", "base_path": os.path.join(self.output_dir, "status")},
        )
        task.start()
        task.join()

    def _chain_for_path(self, path: str) -> str:
        folder = os.path.basename(os.path.dirname(path))
        for chain in self.target_chains:
            if _dump_folder(chain) == folder:
                return chain
        raise ValueError(f"{path} is not in a target chain's folder")


def select_online_branch(rows: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """
    Picks the chain's single online branch. A branch marked online by both its
    StoreType and its name beats one marked by either signal alone; among equals
    the first listed wins.
    """
    def score(row):
        by_type = _text(row.get("storetype")) in ONLINE_STORE_TYPES
        name = _text(row.get("storename")).lower()
        by_name = any(keyword.lower() in name for keyword in settings.scraper.online_branch_keywords)
        return 2 * by_type + by_name

    candidates = [row for row in rows if score(row) > 0]
    if not candidates:
        return None
    best = max(candidates, key=score)
    tied = [row for row in candidates if score(row) == score(best)]
    if len(tied) > 1:
        logger.warning(
            "Multiple online branch candidates %s; using %s",
            [_text(r.get("storename")) for r in tied], _text(best.get("storename")),
        )
    return best


def online_price_file_regex(
    online_branches: List[Dict[str, Any]], dates: List[datetime.date], prefixes: tuple = ("PriceFull",)
) -> str:
    # Chains name files either PriceFull<chain>-<sub_chain>-<store>-<date>-<time>
    # (Shufersal) or pricefull<chain>-<store>-<datetime> (Rami Levy), with the
    # store id zero-padded to a varying width. Requiring the date right after the
    # store id stops a sub-chain number from being read as the store id.
    date_pattern = "|".join(d.strftime("%Y%m%d") for d in dates)
    alternatives = [
        rf"{re.escape(b['chain_id'])}-(?:\d+-)?0*{int(b['branch_id'])}-(?:{date_pattern})"
        for b in online_branches
    ]
    return rf"(?i)^(?:{'|'.join(prefixes)})(?:{'|'.join(alternatives)})"


def _file_branch_key(path: str) -> tuple:
    dump = file_name_to_components(os.path.dirname(path), os.path.basename(path))
    return _branch_key(dump.extracted_chain_id, dump.extracted_store_number)


def to_models(branches: List[Dict[str, Any]], prices: List[Dict[str, Any]]) -> tuple:
    """
    Validates the parsed dicts through the Pydantic models, splitting each
    price dict into a product and a price record. Products are de-duplicated
    by barcode. Invalid rows are logged and skipped rather than failing the run.
    """
    branch_models = [BranchModel.model_validate(b) for b in branches]
    products: Dict[str, ProductModel] = {}
    price_models = []
    invalid = 0
    for record in prices:
        try:
            product = ProductModel.model_validate(record)
            price = PriceRecordModel.model_validate(record)
        except ValidationError as error:
            invalid += 1
            logger.debug("Invalid price row %s: %s", record, error)
            continue
        products.setdefault(product.barcode, product)
        price_models.append(price)
    if invalid:
        logger.warning("Skipped %d price rows that failed validation", invalid)
    return branch_models, list(products.values()), price_models


def store_row_to_record(row: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "chain_id": _text(row.get("chainid")),
        "chain_name": _text(row.get("chainname")),
        "branch_id": _text(row.get("storeid")),
        "branch_name": _text(row.get("storename")),
        "city": _text(row.get("city")),
        "delivery_enabled": True,
    }


def price_row_to_record(row: Dict[str, Any], chain: str, date: str) -> Optional[Dict[str, Any]]:
    """Maps a parsed PriceFull row to our schema, or None if the row is unusable."""
    code = _text(row.get("itemcode"))
    name = _first_text(row, NAME_FIELDS)
    is_universal = is_universal_barcode(row, code)
    try:
        price = float(_text(row.get("itemprice")))
    except ValueError:
        return None
    if not code or not name or price <= 0:
        return None

    return {
        "barcode": code if is_universal else f"{CHAINS[chain].slug}_{code}",
        "chain_id": _text(row.get("chainid")),
        "branch_id": _text(row.get("storeid")),
        "price": price,
        "name": name,
        "manufacturer": _first_text(row, MANUFACTURER_FIELDS),
        "is_private_label": is_private_label(row),
        "is_universal_barcode": is_universal,
        **pack_details(row),
        "date": date,
    }


def pack_details(row: Dict[str, Any]) -> Dict[str, Any]:
    """
    What one price buys, in base units (see src/units.py): a weighed item's
    price is per 1 kg, so its pack is 1000 g; a 1 L carton is 1000 ml; items
    counted in packages are "unit". Unknown units or sizes give unit "" and
    pack_size None, so the product can still be bought per package.
    """
    is_weighted = _text(row.get("bisweighted")) == "1"
    try:
        quantity = float(_text(row.get("quantity")))
    except ValueError:
        quantity = 0.0
    converted = to_base(quantity, _text(row.get("unitqty"))) if quantity > 0 else None
    if converted is None:
        return {"is_weighted": is_weighted, "unit": "", "pack_size": None}
    unit, pack_size = converted
    return {"is_weighted": is_weighted, "unit": unit, "pack_size": pack_size}


def is_universal_barcode(row: Dict[str, Any], code: str) -> bool:
    if _text(row.get("itemtype")) == INTERNAL_ITEM_TYPE:
        return False
    if _text(row.get("bisweighted")) == "1":
        return False
    if len(code) < MIN_UNIVERSAL_BARCODE_LENGTH:
        return False
    return not (len(code) == 13 and code.startswith("2"))


def is_private_label(row: Dict[str, Any]) -> bool:
    # The price files carry no private-label flag; chains brand their own
    # products with the chain name, in the manufacturer field or the item name.
    text = f"{_first_text(row, MANUFACTURER_FIELDS)} {_first_text(row, NAME_FIELDS)}"
    return any(keyword in text for keyword in settings.scraper.private_label_keywords)


def _branch_key(chain_id: str, branch_id: str) -> tuple:
    # Store ids are zero-padded inconsistently ("39" vs "039"), so compare as numbers.
    return (_text(chain_id), int(_text(branch_id) or 0))


def _branch_keys(branches: List[Dict[str, Any]]) -> set:
    return {_branch_key(b["chain_id"], b["branch_id"]) for b in branches}


def _dump_folder(chain: str) -> str:
    return DumpFolderNames[CHAINS[chain].package_name].value


def _read_rows(chain: str, path: str) -> List[Dict[str, Any]]:
    dump = file_name_to_components(os.path.dirname(path), os.path.basename(path))
    converter = ParserFactory[CHAINS[chain].package_name].value()

    async def collect():
        return [row async for row in converter.read(dump)]

    return asyncio.run(collect())


def _first_text(row: Dict[str, Any], fields: List[str]) -> str:
    for field in fields:
        value = _text(row.get(field))
        if value:
            return value
    return ""


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


if __name__ == "__main__":
    # The scraper uses multiprocessing, which on Windows requires this entry-point guard.
    logging.basicConfig(level=logging.INFO)
    # --no-download re-syncs the files already on disk into the database.
    result = SupermarketDataPipeline().run_pipeline(download="--no-download" not in sys.argv)
    for branch in result["online_branches"]:
        outcome = result["synced"].get(branch["branch_id"], "no price file")
        print(f"{branch['chain_name']} | {branch['branch_name']} (branch {branch['branch_id']}): {outcome}")
        promotions = result["promotions_synced"].get(branch["branch_id"], "no promotions file")
        print(f"    promotions: {promotions}")
