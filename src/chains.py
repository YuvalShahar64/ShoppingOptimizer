"""
Every chain the project supports. config.json refers to chains by label
("RamiLevy"); the chains' files and the database by their GS1 chain id.
"""
from dataclasses import dataclass
from typing import Dict


@dataclass(frozen=True)
class ChainInfo:
    chain_id: str
    # The enum name shared by il-supermarket-scraper and il-supermarket-parser.
    package_name: str
    # Prefixed to chain-internal item codes so they cannot collide across chains.
    slug: str


CHAINS: Dict[str, ChainInfo] = {
    "RamiLevy": ChainInfo(chain_id="7290058140886", package_name="RAMI_LEVY", slug="rami_levy"),
    "Shufersal": ChainInfo(chain_id="7290027600007", package_name="SHUFERSAL", slug="shufersal"),
}

LABELS_BY_CHAIN_ID: Dict[str, str] = {info.chain_id: label for label, info in CHAINS.items()}
