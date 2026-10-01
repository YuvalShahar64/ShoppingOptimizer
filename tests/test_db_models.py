import pytest
from pydantic import ValidationError

from src.db.models import BranchModel, PriceRecordModel, ProductModel
from src.db.mongo import branch_upsert_ops, price_upsert_ops, product_upsert_ops

PRICE = {"barcode": "7290017023212", "chain_id": "7290058140886", "branch_id": "039",
         "price": 12.5, "date": "2026-10-01"}
PRODUCT = {"barcode": "7290017023212", "name": "רביעיית פחיות שוופס",
           "is_private_label": False, "is_universal_barcode": True}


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


def test_branch_upsert_is_keyed_by_chain_and_branch():
    branch = BranchModel(chain_id="7290027600007", chain_name="שופרסל", branch_id="413",
                         branch_name="שופרסל ONLINE", delivery_enabled=True)

    [op] = branch_upsert_ops([branch])

    assert op._filter == {"chain_id": "7290027600007", "branch_id": "413"}
    assert op._doc["$set"]["branch_name"] == "שופרסל ONLINE"
    assert op._upsert is True


def test_product_upsert_uses_barcode_as_id_and_preserves_category():
    [op] = product_upsert_ops([ProductModel.model_validate(PRODUCT)])

    assert op._filter == {"_id": "7290017023212"}
    assert "canonical_category" not in op._doc["$set"]
    assert op._doc["$setOnInsert"] == {"canonical_category": ""}
    assert op._upsert is True


def test_price_upsert_is_keyed_by_barcode_chain_and_branch():
    [op] = price_upsert_ops([PriceRecordModel.model_validate(PRICE)])

    assert op._filter == {"barcode": "7290017023212", "chain_id": "7290058140886", "branch_id": "039"}
    assert op._doc == {"$set": {"price": 12.5, "date": "2026-10-01"}}
    assert op._upsert is True
