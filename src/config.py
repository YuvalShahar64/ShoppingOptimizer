"""
Loads config.json and .env from the project root once, on first import.

    from src.config import settings
    settings.scraper.target_chains
"""
import json
from pathlib import Path
from typing import Dict, List, Optional

from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field, model_validator

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = PROJECT_ROOT / "config.json"

# Variables already set in the environment win over .env.
load_dotenv(PROJECT_ROOT / ".env", override=False)

# extra="forbid" turns a misspelled key in config.json into a startup error.
_SECTION = ConfigDict(extra="forbid")


class ScraperSettings(BaseModel):
    model_config = _SECTION

    target_chains: List[str] = Field(min_length=1)
    online_branch_keywords: List[str]
    private_label_keywords: List[str]
    output_directory: str
    # Today's price file may not be published yet, so yesterday's is fetched too.
    price_file_days: int = Field(ge=1)

    @property
    def output_path(self) -> Path:
        """output_directory, resolved against the project root when relative."""
        return _resolve(self.output_directory)


class DatabaseSettings(BaseModel):
    model_config = _SECTION

    # SQLite database file.
    path: str
    # A branch snapshot smaller than this fraction of the prices already stored
    # for the branch is refused, so a broken download can't wipe the branch.
    min_snapshot_ratio: float = Field(gt=0, le=1)

    @property
    def db_path(self) -> Path:
        """path, resolved against the project root when relative."""
        return _resolve(self.path)


def _resolve(path: str) -> Path:
    resolved = Path(path)
    return resolved if resolved.is_absolute() else PROJECT_ROOT / resolved


class DeliverySettings(BaseModel):
    """A chain's online delivery terms, in NIS. These aren't in the chains'
    published files, so they're entered by hand from the chains' sites."""
    model_config = _SECTION

    fee: float = Field(ge=0)
    # Delivery is free when the chain's subtotal reaches this; null = never free.
    free_delivery_threshold: Optional[float] = Field(gt=0)
    # A chain can only be used if its subtotal reaches this; null = no minimum.
    min_order: Optional[float] = Field(ge=0)
    # Whether you belong to the chain's club (Rami Levy's means paying with its
    # credit card). Members get the chain's member-only promotions and member_fee.
    club_member: bool
    # Delivery fee for club members, if the chain offers one; null = same as fee.
    member_fee: Optional[float] = Field(ge=0)


class OptimizerSettings(BaseModel):
    model_config = _SECTION

    # Keyed by chain label (src/chains.py), e.g. "RamiLevy".
    delivery: Dict[str, DeliverySettings]
    # Online stores sell weighed items in fixed steps; requested weights must be a multiple.
    weighed_step_kg: float = Field(gt=0)
    # A chain's prices are used only if its latest snapshot is from the last
    # this-many days (2: today's or yesterday's file); older chains are left out.
    max_price_age_days: int = Field(ge=1)


class AddressSettings(BaseModel):
    """A delivery address, written as the shopper would ("שדרות בן גוריון");
    each chain's cart adapter matches it to the site's own spelling."""
    model_config = _SECTION

    city: str = Field(min_length=1)
    street: str = Field(min_length=1)
    # A string, since house numbers can carry a letter ("12א").
    number: str = Field(min_length=1)


class CartSettings(BaseModel):
    model_config = _SECTION

    # Where the chains deliver; it decides which store's stock fills the cart.
    # null = give it on the command line (--city, --street, --house-number).
    address: Optional[AddressSettings]
    # How long a window waits for the shopper (to log in, type an SMS code, or
    # check out) before closing.
    checkout_window_minutes: int = Field(ge=1)
    # Where each chain's login session (cookies, never a password) is kept, so
    # the shopper logs in once, not on every run.
    session_directory: str

    @property
    def session_path(self) -> Path:
        """session_directory, resolved against the project root when relative."""
        return _resolve(self.session_directory)


class StockSettings(BaseModel):
    model_config = _SECTION

    # Where each chain's stock answers for an address are kept for the day.
    cache_directory: str

    @property
    def cache_path(self) -> Path:
        """cache_directory, resolved against the project root when relative."""
        return _resolve(self.cache_directory)


class Settings(BaseModel):
    model_config = _SECTION

    scraper: ScraperSettings
    database: DatabaseSettings
    optimizer: OptimizerSettings
    cart: CartSettings
    stock: StockSettings

    @model_validator(mode="after")
    def _delivery_for_every_target_chain(self):
        missing = set(self.scraper.target_chains) - set(self.optimizer.delivery)
        if missing:
            raise ValueError(f"optimizer.delivery has no entry for target chains {sorted(missing)}")
        return self


def load_settings(path: Path = CONFIG_PATH) -> Settings:
    with open(path, encoding="utf-8") as f:
        return Settings.model_validate(json.load(f))


settings = load_settings()
