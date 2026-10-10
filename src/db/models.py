from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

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


PROMOTION_KINDS = ("bundle", "percent_off", "buy_x_get_y", "weighed_price")


class PromotionItemModel(BaseModel):
    model_config = _STRICT

    barcode: str = Field(min_length=1)
    is_gift: bool = False


class PromotionModel(BaseModel):
    """
    A chain's deal, normalized from its PromoFull file (src/pipeline/promotions.py):
    - bundle:        min_qty units of the items for discounted_price in total
                     (min_qty 1 = a sale price per unit)
    - percent_off:   discount_rate percent off each unit, from min_qty units
    - buy_x_get_y:   of every min_qty units, only paid_qty are paid for (2+1: 3, 2)
    - weighed_price: discounted_price per kg, when buying at least min_qty kg
    Deals that can't be decoded safely are kept with supported=False and the reason.
    """
    model_config = _STRICT

    chain_id: str = Field(min_length=1)
    branch_id: str = Field(min_length=1)
    promotion_id: str = Field(min_length=1)
    description: str
    kind: Optional[str] = None
    min_qty: Optional[float] = Field(default=None, gt=0)
    discounted_price: Optional[float] = Field(default=None, ge=0)
    discount_rate: Optional[float] = Field(default=None, gt=0, le=100)
    paid_qty: Optional[int] = Field(default=None, ge=0)
    # Times the deal can be used per order; None = unlimited.
    max_uses: Optional[int] = Field(default=None, ge=1)
    member_only: bool
    starts_at: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$")
    ends_at: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$")
    supported: bool
    unsupported_reason: str = ""
    items: List[PromotionItemModel] = Field(min_length=1)

    @field_validator("kind")
    @classmethod
    def _known_kind(cls, kind: Optional[str]) -> Optional[str]:
        if kind is not None and kind not in PROMOTION_KINDS:
            raise ValueError(f"unknown promotion kind {kind!r}")
        return kind
