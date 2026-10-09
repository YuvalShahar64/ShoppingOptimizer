from typing import Optional

from pydantic import BaseModel, ConfigDict, Field

# strict: no type coercion (e.g. "12.5" is not accepted as a price).
# extra="ignore": the pipeline's dicts carry fields for several models at once.
_STRICT = ConfigDict(strict=True, extra="ignore")


class BranchModel(BaseModel):
    model_config = _STRICT

    chain_id: str = Field(min_length=1)
    chain_name: str
    branch_id: str = Field(min_length=1)
    branch_name: str
    delivery_enabled: bool


class ProductModel(BaseModel):
    """Stored in the products table, keyed by `barcode`."""
    model_config = _STRICT

    barcode: str = Field(min_length=1)
    name: str = Field(min_length=1)
    # As written in the chain's file ("תנובה", "לא ידוע", ...); input for the
    # NLP phase, which derives `brand` from it and the name.
    manufacturer: str
    # Assigned by the NLP phase, never by the pipeline; kept across syncs.
    canonical_category: str = ""
    brand: str = ""
    # A chain's own brand (מותג פרטי). Still a normal candidate: it is only
    # left out when the shopper names a different brand.
    is_private_label: bool
    is_universal_barcode: bool
    # Sold by weight; its price is then per 1 kg (pack_size 1000 g).
    is_weighted: bool
    # Base unit from src/units.py ("g", "ml", "cm", "unit"), or "" if unknown.
    unit: str
    # How many base units one price buys, e.g. 1000 for a 1 L carton; None if unknown.
    pack_size: Optional[float] = Field(gt=0)


class PriceRecordModel(BaseModel):
    model_config = _STRICT

    barcode: str = Field(min_length=1)
    chain_id: str = Field(min_length=1)
    branch_id: str = Field(min_length=1)
    price: float = Field(gt=0)
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
