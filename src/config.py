"""
Loads config.json and .env from the project root once, on first import.

    from src.config import settings
    settings.scraper.target_chains
"""
import json
from pathlib import Path
from typing import List

from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field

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


class OptimizerSettings(BaseModel):
    model_config = _SECTION

    default_delivery_fee: float = Field(ge=0)
    # Online stores sell weighed items in fixed steps; requested weights must be a multiple.
    weighed_step_kg: float = Field(gt=0)
    # A chain's prices are used only if its latest snapshot is from the last
    # this-many days (2: today's or yesterday's file); older chains are left out.
    max_price_age_days: int = Field(ge=1)


class Settings(BaseModel):
    model_config = _SECTION

    scraper: ScraperSettings
    database: DatabaseSettings
    optimizer: OptimizerSettings


def load_settings(path: Path = CONFIG_PATH) -> Settings:
    with open(path, encoding="utf-8") as f:
        return Settings.model_validate(json.load(f))


settings = load_settings()
