import datetime
import os
import re

from src.pipeline.updater import (
    SupermarketDataPipeline,
    is_private_label,
    online_price_file_regex,
    price_row_to_record,
    select_online_branch,
    store_row_to_record,
)

RAMI_ONLINE = {"chain_id": "7290058140886", "branch_id": "039"}
SHUFERSAL_ONLINE = {"chain_id": "7290027600007", "branch_id": "413"}
DATES = [datetime.date(2026, 10, 1), datetime.date(2026, 9, 30)]


def price_row(**overrides):
    row = {
        "itemcode": "7290017023212",
        "itemtype": "1",
        "itemname": "רביעיית פחיות שוופס",
        "itemprice": "12.50",
        "manufacturename": "יפאורה",
        "chainid": "7290058140886",
        "storeid": "001",
    }
    row.update(overrides)
    return row


def test_store_row_maps_to_schema_and_strips_whitespace():
    row = {
        "chainid": "7290803800003",
        "chainname": "מ. יוחננוף ובניו",
        "storeid": "001",
        "storename": " יוחננוף מפוח ",
        "city": "0",
    }

    assert store_row_to_record(row) == {
        "chain_id": "7290803800003",
        "chain_name": "מ. יוחננוף ובניו",
        "branch_id": "001",
        "branch_name": "יוחננוף מפוח",
        "city": "0",
        "delivery_enabled": True,
    }


def test_price_row_maps_to_schema():
    assert price_row_to_record(price_row(), "RamiLevy", "2026-10-01") == {
        "barcode": "7290017023212",
        "chain_id": "7290058140886",
        "branch_id": "001",
        "price": 12.5,
        "name": "רביעיית פחיות שוופס",
        "is_private_label": False,
        "date": "2026-10-01",
    }


def test_private_label_by_manufacturer_is_excluded():
    row = price_row(itemname="אפונה 1 ק\"ג", manufacturename="רמי לוי")

    assert is_private_label(row, "RamiLevy")
    assert price_row_to_record(row, "RamiLevy", "2026-10-01") is None


def test_private_label_by_item_name_is_excluded():
    row = price_row(itemname="חלה קלועה 500 גרם שופרסל", manufacturename="---")

    assert price_row_to_record(row, "Shufersal", "2026-10-01") is None


def test_another_chains_brand_is_not_a_private_label_here():
    # A Shufersal-branded item sold at Rami Levy is not Rami Levy's private label.
    row = price_row(itemname="חלה קלועה שופרסל")

    assert not is_private_label(row, "RamiLevy")


def test_word_containing_parti_is_not_a_private_label():
    row = price_row(manufacturename="אגודת הכורמים הקואופרטיב")

    assert not is_private_label(row, "Shufersal")


def test_internal_item_code_is_kept_for_name_matching():
    row = price_row(itemcode="1022788", itemtype="0", itemname="גבינת פקורינו")

    record = price_row_to_record(row, "Yochananof", "2026-10-01")

    assert record["barcode"] == "1022788"
    assert record["name"] == "גבינת פקורינו"


def test_invalid_or_non_positive_price_is_excluded():
    assert price_row_to_record(price_row(itemprice=""), "RamiLevy", "2026-10-01") is None
    assert price_row_to_record(price_row(itemprice="0.00"), "RamiLevy", "2026-10-01") is None


def store_row(storeid, storename, storetype="1"):
    return {"chainid": "7290058140886", "chainname": "רמי לוי", "storeid": storeid,
            "storename": storename, "storetype": storetype, "city": "3000"}


def test_online_branch_selected_by_store_type_and_name():
    rows = [
        store_row("001", "תלפיות"),
        store_row("038", "משלוחים צפון"),
        store_row("039", "מרלוג אינטרנט", storetype="2"),
    ]

    assert select_online_branch(rows)["storeid"] == "039"


def test_online_branch_selected_by_store_type_alone():
    # Yochananof's online branch has no online keyword in its name.
    rows = [store_row("001", "יוחננוף מפוח"), store_row("150", "הדרים פיקאפ", storetype="2")]

    assert select_online_branch(rows)["storeid"] == "150"


def test_online_branch_selected_by_name_when_store_type_missing():
    rows = [store_row("001", "תלפיות", storetype=""), store_row("413", "שופרסל ONLINE", storetype="")]

    assert select_online_branch(rows)["storeid"] == "413"


def test_no_online_branch_returns_none():
    assert select_online_branch([store_row("001", "תלפיות")]) is None


def test_price_file_regex_matches_only_online_branches():
    pattern = re.compile(online_price_file_regex([RAMI_ONLINE, SHUFERSAL_ONLINE], DATES))

    assert pattern.search("PriceFull7290058140886-001-039-20261001-001000.xml")
    assert pattern.search("pricefull7290058140886-039-202609300518.gz")
    assert pattern.search("PriceFull7290027600007-002-413-20260930-030000.xml")
    assert not pattern.search("PriceFull7290058140886-001-001-20261001-001000.xml")
    assert not pattern.search("pricefull7290058140886-001-202609300518.gz")
    assert not pattern.search("PriceFull7290058140886-001-0390-20261001-001000.xml")
    assert not pattern.search("PriceFull7290027600007-002-039-20260930-030000.xml")
    assert not pattern.search("Price7290058140886-001-039-20261001-001000.xml")
    assert not pattern.search("pricefull7290058140886-039-202609290518.gz")


def test_price_file_regex_does_not_read_sub_chain_as_store_id():
    pattern = re.compile(online_price_file_regex([{"chain_id": "7290027600007", "branch_id": "1"}], DATES))

    assert not pattern.search("PriceFull7290027600007-001-039-20260930-030000.xml")
    assert pattern.search("PriceFull7290027600007-002-001-20260930-030000.xml")


def test_collect_latest_files_keeps_newest_stores_per_chain_and_prices_per_online_branch(tmp_path):
    rami = tmp_path / "RamiLevy"
    rami.mkdir()
    for name in [
        "Stores7290058140886-000-20260929-050500.xml",
        "Stores7290058140886-000-20261001-050500.xml",
        "PriceFull7290058140886-001-039-20260930-001000.xml",
        "PriceFull7290058140886-001-039-20261001-001000.xml",
        "PriceFull7290058140886-001-001-20261001-001000.xml",
        "notes.json",
    ]:
        (rami / name).write_text("")

    files = SupermarketDataPipeline(output_dir=str(tmp_path)).collect_latest_files([RAMI_ONLINE])

    assert [os.path.basename(f) for f in files["stores"]] == [
        "Stores7290058140886-000-20261001-050500.xml",
    ]
    assert [os.path.basename(f) for f in files["prices"]] == [
        "PriceFull7290058140886-001-039-20261001-001000.xml",
    ]


def test_parse_prices_skips_files_of_other_branches(tmp_path):
    # The file is empty, so parsing it would fail; skipping means it is never read.
    rami = tmp_path / "RamiLevy"
    rami.mkdir()
    physical = rami / "PriceFull7290058140886-001-001-20261001-001000.xml"
    physical.write_text("")

    pipeline = SupermarketDataPipeline(output_dir=str(tmp_path))

    assert pipeline.parse_and_filter_prices([str(physical)], [RAMI_ONLINE]) == []


def test_delete_price_files_except_keeps_only_given_files(tmp_path):
    rami = tmp_path / "RamiLevy"
    rami.mkdir()
    names = [
        "Stores7290058140886-000-20261001-050500.xml",
        "pricefull7290058140886-039-202609290518.xml",
        "pricefull7290058140886-039-202609300518.xml",
        "PriceFull7290058140886-001-001-20261001-001000.xml",
    ]
    for name in names:
        (rami / name).write_text("")

    pipeline = SupermarketDataPipeline(output_dir=str(tmp_path))
    pipeline.delete_price_files_except([str(rami / "pricefull7290058140886-039-202609300518.xml")])

    assert sorted(os.listdir(rami)) == [
        "Stores7290058140886-000-20261001-050500.xml",
        "pricefull7290058140886-039-202609300518.xml",
    ]
