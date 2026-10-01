import asyncio
import datetime
import logging
import os
import re
import tempfile
from typing import List, Dict, Any, Optional

from il_supermarket_scarper import ScarpingTask, FileTypesFilters, DumpFolderNames
from il_supermarket_scarper.utils import _now as now_in_israel
from il_supermarket_parsers.parser_factory import ParserFactory
from il_supermarket_parsers.utils.loading_utils import DumpFile, file_name_to_components

logger = logging.getLogger(__name__)

# Our chain label -> the enum name shared by the scraper and parser packages.
CHAIN_PACKAGE_NAMES = {
    "RamiLevy": "RAMI_LEVY",
    "Shufersal": "SHUFERSAL",
    "Yochananof": "YOHANANOF",
}

# The price files carry no private-label flag. Chains brand their own products
# with the chain name, in the manufacturer field or the item name.
PRIVATE_LABEL_MARKERS = {
    "RamiLevy": ["רמי לוי"],
    "Shufersal": ["שופרסל"],
    "Yochananof": ["יוחננוף"],
}
GENERIC_PRIVATE_LABEL_MARKER = "מותג פרטי"

# V1 location strategy: each chain is priced by its single online fulfillment
# branch. The Stores files mark it with StoreType 2 (online) or 3 (physical +
# online); branch-name keywords are a fallback when a chain omits the type.
ONLINE_STORE_TYPES = {"2", "3"}
ONLINE_BRANCH_KEYWORDS = ["online", "אינטרנט", "משלוח", "מרלוג"]

# Chain servers keep weeks of history. Only today's and yesterday's price files
# are fetched, since today's may not be published yet when the job runs.
PRICE_FILE_DAYS = 2


class SupermarketDataPipeline:
    def __init__(self, output_dir: Optional[str] = None):
        self.output_dir = output_dir or os.path.join(tempfile.gettempdir(), "supermarket_data")
        # We are focusing on a subset of chains for V1
        self.target_chains = ["RamiLevy", "Shufersal", "Yochananof"]

    def download_stores(self) -> List[str]:
        """
        Uses il-supermarket-scraper to download the 'Stores' XMLs for the target
        chains. Returns the newest Stores file per chain.
        """
        logger.info("Downloading stores data...")
        self._scrape([FileTypesFilters.STORE_FILE.name])
        return self.collect_latest_files()["stores"]

    def download_online_prices(self, online_branches: List[Dict[str, Any]]) -> List[str]:
        """
        Downloads the recent 'PricesFull' XMLs of the online branches only. The
        scraper matches file_name_regex against the chains' file listings before
        downloading, so physical branches' and older files are never fetched.
        Returns the newest PriceFull file per online branch, and deletes every
        other PriceFull file from disk.
        """
        logger.info("Downloading online branches' prices data...")
        if not online_branches:
            return []
        today = now_in_israel().date()
        dates = [today - datetime.timedelta(days=d) for d in range(PRICE_FILE_DAYS)]
        self._scrape([FileTypesFilters.PRICE_FULL_FILE.name], online_price_file_regex(online_branches, dates))
        latest = self.collect_latest_files(online_branches)["prices"]
        self.delete_price_files_except(latest)
        return latest

    def delete_price_files_except(self, keep: List[str]) -> None:
        """Deletes PriceFull files that are superseded or not from an online branch."""
        keep_paths = {os.path.normcase(os.path.abspath(p)) for p in keep}
        for chain in self.target_chains:
            folder = os.path.join(self.output_dir, _dump_folder(chain))
            if not os.path.isdir(folder):
                continue
            for file_name in os.listdir(folder):
                path = os.path.join(folder, file_name)
                if not file_name.lower().startswith("pricefull"):
                    continue
                if os.path.normcase(os.path.abspath(path)) in keep_paths:
                    continue
                logger.debug("Deleting %s", path)
                os.remove(path)

    def collect_latest_files(self, online_branches: Optional[List[Dict[str, Any]]] = None) -> Dict[str, List[str]]:
        """
        Scans self.output_dir for the newest Stores file per chain and the newest
        PriceFull file per branch, restricted to `online_branches` when given.
        The scraper skips files it already has, so this also picks up files
        downloaded by earlier runs.
        """
        wanted = _branch_keys(online_branches) if online_branches is not None else None
        latest_stores: Dict[str, DumpFile] = {}
        latest_prices: Dict[tuple, DumpFile] = {}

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
                elif dump.detected_filetype == FileTypesFilters.PRICE_FULL_FILE:
                    key = _branch_key(dump.extracted_chain_id, dump.extracted_store_number)
                    if wanted is not None and key not in wanted:
                        continue
                    current = latest_prices.get(key)
                    if current is None or dump.extracted_date > current.extracted_date:
                        latest_prices[key] = dump

        return {
            "stores": sorted(d.get_full_path for d in latest_stores.values()),
            "prices": sorted(d.get_full_path for d in latest_prices.values()),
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
        Must enforce V1 Architectural Decision: EXCLUDE private labels (מותג פרטי).
        Items with chain-internal codes (ItemType 0, e.g. weighed produce) are
        kept; the NLP phase matches them by name instead of barcode.
        Transforms the parsed objects into our Database schema:
        {
            "barcode": str,
            "chain_id": str,
            "branch_id": str,
            "price": float,
            "name": str,
            "is_private_label": bool,
            "date": str (YYYY-MM-DD)
        }
        """
        logger.info("Parsing prices data...")
        wanted = _branch_keys(online_branches)
        prices = []
        excluded = 0
        for path in file_paths:
            dump = file_name_to_components(os.path.dirname(path), os.path.basename(path))
            if _branch_key(dump.extracted_chain_id, dump.extracted_store_number) not in wanted:
                logger.debug("Skipping non-online price file %s", path)
                continue
            chain = self._chain_for_path(path)
            date = dump.extracted_date.strftime("%Y-%m-%d")
            for row in _read_rows(chain, path):
                record = price_row_to_record(row, chain, date)
                if record is None:
                    excluded += 1
                else:
                    prices.append(record)
        logger.info("Parsed %d prices, excluded %d", len(prices), excluded)
        return prices

    def run_pipeline(self) -> Dict[str, Any]:
        """
        Orchestrates the download, parse, and (future) database upsert.
        """
        online_branches = self.parse_stores(self.download_stores())
        price_files = self.download_online_prices(online_branches)
        prices = self.parse_and_filter_prices(price_files, online_branches)

        # We will inject the MongoDB upsert logic here in the next phase.
        logger.info("Pipeline execution complete.")
        return {"online_branches": online_branches, "prices": prices}

    def _scrape(self, files_types: List[str], file_name_regex: Optional[str] = None) -> None:
        task = ScarpingTask(
            enabled_scrapers=[CHAIN_PACKAGE_NAMES[c] for c in self.target_chains],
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
        by_name = any(keyword in name for keyword in ONLINE_BRANCH_KEYWORDS)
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


def online_price_file_regex(online_branches: List[Dict[str, Any]], dates: List[datetime.date]) -> str:
    # Chains name files either PriceFull<chain>-<sub_chain>-<store>-<date>-<time>
    # (Shufersal) or pricefull<chain>-<store>-<datetime> (Rami Levy), with the
    # store id zero-padded to a varying width. Requiring the date right after the
    # store id stops a sub-chain number from being read as the store id.
    date_pattern = "|".join(d.strftime("%Y%m%d") for d in dates)
    alternatives = [
        rf"{re.escape(b['chain_id'])}-(?:\d+-)?0*{int(b['branch_id'])}-(?:{date_pattern})"
        for b in online_branches
    ]
    return rf"(?i)^PriceFull(?:{'|'.join(alternatives)})"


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
    """Maps a parsed PriceFull row to our schema, or None if the row is excluded."""
    if is_private_label(row, chain):
        return None

    barcode = _text(row.get("itemcode"))
    try:
        price = float(_text(row.get("itemprice")))
    except ValueError:
        return None
    if not barcode or price <= 0:
        return None

    return {
        "barcode": barcode,
        "chain_id": _text(row.get("chainid")),
        "branch_id": _text(row.get("storeid")),
        "price": price,
        "name": _text(row.get("itemname")),
        "is_private_label": False,
        "date": date,
    }


def is_private_label(row: Dict[str, Any], chain: str) -> bool:
    text = f"{_text(row.get('manufacturename'))} {_text(row.get('itemname'))}"
    markers = PRIVATE_LABEL_MARKERS.get(chain, []) + [GENERIC_PRIVATE_LABEL_MARKER]
    return any(marker in text for marker in markers)


def _branch_key(chain_id: str, branch_id: str) -> tuple:
    # Store ids are zero-padded inconsistently ("39" vs "039"), so compare as numbers.
    return (_text(chain_id), int(_text(branch_id) or 0))


def _branch_keys(branches: List[Dict[str, Any]]) -> set:
    return {_branch_key(b["chain_id"], b["branch_id"]) for b in branches}


def _dump_folder(chain: str) -> str:
    return DumpFolderNames[CHAIN_PACKAGE_NAMES[chain]].value


def _read_rows(chain: str, path: str) -> List[Dict[str, Any]]:
    dump = file_name_to_components(os.path.dirname(path), os.path.basename(path))
    converter = ParserFactory[CHAIN_PACKAGE_NAMES[chain]].value()

    async def collect():
        return [row async for row in converter.read(dump)]

    return asyncio.run(collect())


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


if __name__ == "__main__":
    # The scraper uses multiprocessing, which on Windows requires this entry-point guard.
    logging.basicConfig(level=logging.INFO)
    result = SupermarketDataPipeline().run_pipeline()
    for branch in result["online_branches"]:
        count = sum(
            1 for p in result["prices"]
            if _branch_key(p["chain_id"], p["branch_id"]) == _branch_key(branch["chain_id"], branch["branch_id"])
        )
        print(f"{branch['chain_name']} | {branch['branch_name']} (branch {branch['branch_id']}): {count} prices")
    print(f"Total prices: {len(result['prices'])}")
