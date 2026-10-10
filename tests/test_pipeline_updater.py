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
    to_models,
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
        "bisweighted": "0",
        "quantity": "1320",
        "unitqty": 'מ"ל',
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
        "manufacturer": "יפאורה",
        "is_private_label": False,
        "is_universal_barcode": True,
        "is_weighted": False,
        "unit": "ml",
        "pack_size": 1320.0,
        "date": "2026-10-01",
    }


def test_store_brand_by_manufacturer_is_kept_and_marked():
    row = price_row(itemname="אפונה 1 ק\"ג", manufacturename="רמי לוי")

    record = price_row_to_record(row, "RamiLevy", "2026-10-01")

    assert is_private_label(row)
    assert (record["is_private_label"], record["manufacturer"]) == (True, "רמי לוי")


def test_store_brand_by_item_name_is_kept_and_marked():
    row = price_row(itemname="חלה קלועה 500 גרם שופרסל", manufacturename="---")

    assert price_row_to_record(row, "Shufersal", "2026-10-01")["is_private_label"] is True


def test_any_configured_chain_brand_is_a_private_label():
    # private_label_keywords is one list for all chains, so a Shufersal-branded
    # item is marked wherever it is sold.
    row = price_row(itemname="חלה קלועה שופרסל")

    assert is_private_label(row)


def test_word_containing_parti_is_not_a_private_label():
    row = price_row(manufacturename="אגודת הכורמים הקואופרטיב")

    assert not is_private_label(row)


def test_internal_item_code_is_kept_with_chain_prefixed_barcode():
    row = price_row(itemcode="7290000000017", itemtype="0", itemname="עגבניות")

    record = price_row_to_record(row, "RamiLevy", "2026-10-01")

    assert record["barcode"] == "rami_levy_7290000000017"
    assert record["is_universal_barcode"] is False
    assert record["name"] == "עגבניות"


def test_same_internal_code_in_two_chains_gets_distinct_barcodes():
    row = price_row(itemcode="1022788", itemtype="0")

    rami = price_row_to_record(row, "RamiLevy", "2026-10-01")
    shufersal = price_row_to_record(row, "Shufersal", "2026-10-01")

    assert rami["barcode"] != shufersal["barcode"]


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
    # e.g. Yochananof's online branch has no online keyword in its name.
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


def test_to_models_splits_prices_into_products_and_price_records():
    branch = store_row_to_record(store_row("039", "מרלוג אינטרנט", storetype="2"))
    rami = price_row_to_record(price_row(), "RamiLevy", "2026-10-01")
    shufersal = price_row_to_record(price_row(chainid="7290027600007", storeid="413"), "Shufersal", "2026-10-01")
    invalid = dict(rami, price="12.50")

    branches, products, prices = to_models([branch], [rami, shufersal, invalid])

    assert [b.branch_id for b in branches] == ["039"]
    # The same universal barcode at two chains is one product with two prices.
    assert [p.barcode for p in products] == ["7290017023212"]
    assert [(p.chain_id, p.price) for p in prices] == [("7290058140886", 12.5), ("7290027600007", 12.5)]


def rami_online_row(**overrides):
    # Rami Levy's online branch spells the tags <ItemNm> and <ManufacturerName>.
    row = {"itemcode": "7290017023212", "itemtype": "1", "itemnm": "רביעיית פחיות שוופס",
           "itemprice": "12.50", "manufacturername": "יפאורה", "bisweighted": "0",
           "chainid": "7290058140886", "storeid": "39"}
    row.update(overrides)
    return row


def test_alternate_tag_spellings_supply_name_and_private_label_check():
    assert price_row_to_record(rami_online_row(), "RamiLevy", "2026-10-01")["name"] == "רביעיית פחיות שוופס"
    store_brand = price_row_to_record(rami_online_row(manufacturername="רמי לוי"), "RamiLevy", "2026-10-01")
    assert (store_brand["manufacturer"], store_brand["is_private_label"]) == ("רמי לוי", True)


def test_row_without_a_name_is_excluded():
    assert price_row_to_record(rami_online_row(itemnm=""), "RamiLevy", "2026-10-01") is None


def test_weighed_produce_listed_as_item_type_1_gets_chain_prefixed_barcode():
    row = rami_online_row(itemcode="100", itemnm="עגבניה", bisweighted="1")

    record = price_row_to_record(row, "RamiLevy", "2026-10-01")

    assert record["barcode"] == "rami_levy_100"
    assert record["is_universal_barcode"] is False


def test_short_and_in_store_codes_are_not_universal():
    assert price_row_to_record(rami_online_row(itemcode="1022788"), "RamiLevy", "2026-10-01")["barcode"] == "rami_levy_1022788"
    assert price_row_to_record(rami_online_row(itemcode="2000000012345"), "RamiLevy", "2026-10-01")["barcode"] == "rami_levy_2000000012345"
    assert price_row_to_record(rami_online_row(itemcode="72900170"), "RamiLevy", "2026-10-01")["is_universal_barcode"] is True


def test_price_records_take_the_branch_id_from_the_stores_file(tmp_path, monkeypatch):
    rami = tmp_path / "RamiLevy"
    rami.mkdir()
    path = rami / "pricefull7290058140886-039-202609300518.xml"
    path.write_text("")
    monkeypatch.setattr("src.pipeline.updater._read_rows", lambda chain, p: [rami_online_row()])

    prices = SupermarketDataPipeline(output_dir=str(tmp_path)).parse_and_filter_prices([str(path)], [RAMI_ONLINE])

    assert [p["branch_id"] for p in prices] == ["039"]


def test_run_pipeline_syncs_each_branch_and_removes_stale_prices(tmp_path, monkeypatch):
    from src.db.database import DatabaseManager

    rami = tmp_path / "RamiLevy"
    rami.mkdir()
    (rami / "Stores7290058140886-000-20261001-050500.xml").write_text("")
    day_rows = {
        "pricefull7290058140886-039-202610010518.xml": [
            rami_online_row(itemcode="7290000000017", itemprice="10.00"),
            rami_online_row(itemcode="7290000000024", itemprice="5.50"),
            rami_online_row(itemcode="100", itemnm="עגבניה", bisweighted="1", itemprice="4.90"),
        ],
        "pricefull7290058140886-039-202610020518.xml": [
            rami_online_row(itemcode="7290000000017", itemprice="9.90"),
            rami_online_row(itemcode="100", itemnm="עגבניה", bisweighted="1", itemprice="4.90"),
            rami_online_row(itemcode="7290000000048", itemprice="7.00"),
        ],
    }

    def fake_rows(chain, path):
        name = os.path.basename(path)
        if name.startswith("Stores"):
            return [store_row("001", "תלפיות"), store_row("039", "מרלוג אינטרנט", storetype="2")]
        return day_rows[name]

    monkeypatch.setattr("src.pipeline.updater._read_rows", fake_rows)
    monkeypatch.setattr(SupermarketDataPipeline, "_chain_for_path", lambda self, path: "RamiLevy")
    pipeline = SupermarketDataPipeline(output_dir=str(tmp_path))
    pipeline.target_chains = ["RamiLevy"]

    with DatabaseManager(tmp_path / "shopping.db") as db:
        files = list(day_rows)
        (rami / files[0]).write_text("")
        first = pipeline.run_pipeline(db=db, download=False)["synced"]["039"]
        (rami / files[0]).unlink()
        (rami / files[1]).write_text("")
        second = pipeline.run_pipeline(db=db, download=False)["synced"]["039"]

        prices = {r["barcode"]: (r["price"], r["date"]) for r in db.conn.execute("SELECT * FROM prices")}

    assert (first.inserted, first.deleted) == (3, 0)
    assert (second.inserted, second.updated, second.deleted, second.unchanged) == (1, 1, 1, 1)
    assert prices == {
        "7290000000017": (9.9, "2026-10-02"),
        "rami_levy_100": (4.9, "2026-10-01"),
        "7290000000048": (7.0, "2026-10-02"),
    }


def test_weighed_item_is_priced_per_kilo():
    row = rami_online_row(itemcode="100", itemnm="עגבניה", bisweighted="1", quantity="1", unitqty='ק"ג')

    record = price_row_to_record(row, "RamiLevy", "2026-10-01")

    assert (record["is_weighted"], record["unit"], record["pack_size"]) == (True, "g", 1000.0)


def test_pack_size_is_converted_to_base_units_across_spellings():
    shufersal = price_row_to_record(price_row(quantity="1.00", unitqty="ליטר"), "Shufersal", "2026-10-01")
    rami = price_row_to_record(price_row(quantity="340", unitqty="גרם"), "RamiLevy", "2026-10-01")

    assert (shufersal["unit"], shufersal["pack_size"]) == ("ml", 1000.0)
    assert (rami["unit"], rami["pack_size"]) == ("g", 340.0)


def test_unknown_unit_or_missing_size_keeps_the_product_without_a_size():
    unknown = price_row_to_record(price_row(unitqty="קרטון"), "RamiLevy", "2026-10-01")
    zero = price_row_to_record(price_row(quantity="0.00"), "RamiLevy", "2026-10-01")

    assert (unknown["unit"], unknown["pack_size"]) == ("", None)
    assert (zero["unit"], zero["pack_size"]) == ("", None)


def test_snapshot_regex_matches_promotion_files_too():
    pattern = re.compile(online_price_file_regex([RAMI_ONLINE, SHUFERSAL_ONLINE], DATES, prefixes=("PriceFull", "PromoFull")))

    assert pattern.search("promofull7290058140886-039-202610010515.gz")
    assert pattern.search("PromoFull7290027600007-002-413-20261001-034000.gz")
    assert not pattern.search("Promo7290058140886-039-202610010515.gz")
    assert not pattern.search("PromoFull7290058140886-001-001-20261001-001000.gz")


def test_collect_latest_files_finds_the_newest_promotions_per_online_branch(tmp_path):
    rami = tmp_path / "RamiLevy"
    rami.mkdir()
    for name in ["promofull7290058140886-039-202609300515.xml", "promofull7290058140886-039-202610010515.xml",
                 "PromoFull7290058140886-001-001-20261001-001000.xml"]:
        (rami / name).write_text("")

    files = SupermarketDataPipeline(output_dir=str(tmp_path)).collect_latest_files([RAMI_ONLINE])

    assert [os.path.basename(f) for f in files["promotions"]] == ["promofull7290058140886-039-202610010515.xml"]


def test_run_pipeline_syncs_promotions_with_our_barcodes(tmp_path, monkeypatch):
    from src.db.database import DatabaseManager
    from tests.test_promotions import rami_row

    rami = tmp_path / "RamiLevy"
    rami.mkdir()
    files = {
        "Stores7290058140886-000-20261001-050500.xml": [store_row("039", "מרלוג אינטרנט", storetype="2")],
        "pricefull7290058140886-039-202610010518.xml": [
            rami_online_row(itemcode="7290016509830", itemprice="30.00"),
            rami_online_row(itemcode="100", itemnm="עגבניה", bisweighted="1", itemprice="4.90"),
        ],
        "promofull7290058140886-039-202610010515.xml": [
            rami_row(items=("7290016509830",)),
            rami_row(description="עגבניה ב-3.90 לק\"ג", minqty="1", price="3.90", items=("100",)),
            rami_row(coupon="1"),
        ],
    }
    files["promofull7290058140886-039-202610010515.xml"][1]["promotionid"] = "2"
    for name in files:
        (rami / name).write_text("")
    monkeypatch.setattr("src.pipeline.updater._read_rows", lambda chain, path: files[os.path.basename(path)])
    monkeypatch.setattr(SupermarketDataPipeline, "_chain_for_path", lambda self, path: "RamiLevy")
    pipeline = SupermarketDataPipeline(output_dir=str(tmp_path))
    pipeline.target_chains = ["RamiLevy"]

    with DatabaseManager(tmp_path / "shopping.db") as db:
        result = pipeline.run_pipeline(db=db, download=False)
        items = sorted(r[0] for r in db.conn.execute("SELECT barcode FROM promotion_items"))

    assert (result["promotions_synced"]["039"].inserted, result["promotions_synced"]["039"].deleted) == (2, 0)
    # The tomato's chain-internal code 100 is stored under our prefixed barcode.
    assert items == ["7290016509830", "rami_levy_100"]
