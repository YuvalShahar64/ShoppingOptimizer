import pytest
from pydantic import ValidationError

from src.db.models import PriceRecordModel, ProductModel

PRICE = {"barcode": "7290017023212", "chain_id": "7290058140886", "branch_id": "039",
         "price": 12.5, "date": "2026-10-01"}
PRODUCT = {"barcode": "7290017023212", "name": "רביעיית פחיות שוופס", "manufacturer": "יפאורה",
           "is_private_label": False, "is_universal_barcode": True,
           "is_weighted": False, "unit": "ml", "pack_size": 1320.0}


def test_product_canonical_category_defaults_to_empty():
    assert ProductModel.model_validate(PRODUCT).canonical_category == ""


def test_models_reject_coerced_types():
    with pytest.raises(ValidationError):
        PriceRecordModel.model_validate(dict(PRICE, price="12.50"))
    with pytest.raises(ValidationError):
        ProductModel.model_validate(dict(PRODUCT, is_universal_barcode="true"))


def test_price_record_rejects_bad_date_and_non_positive_price():
    with pytest.raises(ValidationError):
        PriceRecordModel.model_validate(dict(PRICE, date="01/10/2026"))
    with pytest.raises(ValidationError):
        PriceRecordModel.model_validate(dict(PRICE, price=0.0))
