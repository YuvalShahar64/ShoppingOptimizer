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
    canonical_category: str = ""
    is_private_label: bool
    is_universal_barcode: bool


class PriceRecordModel(BaseModel):
    model_config = _STRICT

    barcode: str = Field(min_length=1)
    chain_id: str = Field(min_length=1)
    branch_id: str = Field(min_length=1)
    price: float = Field(gt=0)
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
