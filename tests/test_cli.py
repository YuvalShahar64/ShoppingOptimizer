import datetime
import json

import pytest
from typer.testing import CliRunner

from src.cli.main import app
from src.db.database import DatabaseManager
from src.db.models import BranchModel, PriceRecordModel, ProductModel

RAMI = BranchModel(chain_id="7290058140886", chain_name="רמי לוי", branch_id="039",
                   branch_name="מרלוג אינטרנט", delivery_enabled=True)
EGGS = {"kind": "counted", "item": "ביצים", "barcodes": ["eggs"], "count": 2}

runner = CliRunner()


@pytest.fixture
def db_path(tmp_path):
    path = tmp_path / "shop.db"
    with DatabaseManager(path) as db:
        eggs = ProductModel(barcode="eggs", name="ביצים 12 L", manufacturer="", is_private_label=False,
                            is_universal_barcode=True, is_weighted=False, unit="unit", pack_size=1.0)
        # Dated today, so the prices are fresh.
        today = datetime.date.today().isoformat()
        db.sync_branch(RAMI, [eggs], [PriceRecordModel(barcode="eggs", chain_id=RAMI.chain_id,
                                                       branch_id=RAMI.branch_id, price=14.0, date=today)], today)
    return path


def basket(tmp_path, content):
    path = tmp_path / "basket.json"
    path.write_text(content if isinstance(content, str) else json.dumps(content, ensure_ascii=False), encoding="utf-8")
    return str(path)


def run(*args):
    return runner.invoke(app, list(args))


def test_basket_file_prints_the_cheapest_basket_as_json(tmp_path, db_path):
    result = run("--basket", basket(tmp_path, [EGGS]), "--db", str(db_path))

    assert result.exit_code == 0
    output = json.loads(result.stdout)
    assert output["status"] == "success"
    assert output["summary"]["groceries_total"] == 28.0
    assert output["chains"][0]["items"][0]["products"][0]["quantity_unit"] == "packages"


def test_unknown_items_make_a_partial_result(tmp_path, db_path):
    missing = {"kind": "counted", "item": "קוויאר", "barcodes": ["none"], "count": 1}

    result = run("--basket", basket(tmp_path, [EGGS, missing]), "--db", str(db_path))

    assert result.exit_code == 0
    assert json.loads(result.stdout)["unavailable_items"][0]["item"] == "קוויאר"


def test_nothing_buyable_is_an_error_result(tmp_path, db_path):
    missing = {"kind": "counted", "item": "קוויאר", "barcodes": ["none"], "count": 1}

    result = run("--basket", basket(tmp_path, [missing]), "--db", str(db_path))

    assert result.exit_code == 1
    assert json.loads(result.stdout)["status"] == "error"


@pytest.mark.parametrize("content, message", [
    ("not json", "not valid JSON"),
    ([], "no basket lines"),
    ([{"kind": "weighed", "item": "עגבניות", "barcodes": ["t"], "kg": 0.7}], "invalid basket lines"),
    ([{"kind": "counted", "item": "ביצים", "count": 2}], "invalid basket lines"),
])
def test_bad_basket_files_are_refused(tmp_path, db_path, content, message):
    result = run("--basket", basket(tmp_path, content), "--db", str(db_path))

    assert result.exit_code == 2
    assert message in result.stderr and result.stdout == ""


def test_missing_database_is_refused_without_creating_it(tmp_path):
    path = tmp_path / "nothing.db"

    result = run("--basket", basket(tmp_path, [EGGS]), "--db", str(path))

    assert result.exit_code == 2 and "Run the data pipeline" in result.stderr
    assert not path.exists()


def test_free_text_list_needs_the_nlp_layer(tmp_path):
    result = run("--list", "milk, eggs")

    assert result.exit_code == 2 and "NLP layer" in result.stderr


def test_exactly_one_input_is_required(tmp_path):
    assert run().exit_code == 2
    assert run("--list", "milk", "--basket", basket(tmp_path, [EGGS])).exit_code == 2


@pytest.fixture
def fake_carts(monkeypatch):
    """Stands in for the browser steps of --fill-cart."""
    from src.cart import runner
    calls = {}

    def fill_carts(result, address, clear=False):
        calls.update(address=address, clear=clear)
        for chain in result["chains"]:
            chain["cart"] = {"status": "filled", "address": "כהן יעקב 10, באר שבע"}
        return ["handoff"]

    def open_checkout(handoffs, minutes):
        calls.update(handoffs=handoffs, summarized_first="summary" in calls)

    monkeypatch.setattr(runner, "fill_carts", fill_carts)
    monkeypatch.setattr(runner, "summarize", lambda result: calls.update(summary=result))
    monkeypatch.setattr(runner, "open_checkout", open_checkout)
    return calls


def test_fill_cart_adds_a_cart_report_and_opens_checkout_after_the_summary(tmp_path, db_path, fake_carts):
    result = run("--basket", basket(tmp_path, [EGGS]), "--db", str(db_path), "--fill-cart",
                 "--city", "באר שבע", "--street", "יעקב כהן", "--house-number", "10")

    assert result.exit_code == 0
    assert json.loads(result.stdout)["chains"][0]["cart"]["address"] == "כהן יעקב 10, באר שבע"
    assert fake_carts["address"].street == "יעקב כהן"
    assert fake_carts["handoffs"] == ["handoff"] and fake_carts["summarized_first"]
    assert fake_carts["clear"] is False


def test_clear_cart_is_passed_on(tmp_path, db_path, fake_carts):
    result = run("--basket", basket(tmp_path, [EGGS]), "--db", str(db_path), "--fill-cart", "--clear-cart",
                 "--city", "באר שבע", "--street", "יעקב כהן", "--house-number", "10")

    assert result.exit_code == 0 and fake_carts["clear"] is True


def test_clear_cart_needs_fill_cart(tmp_path, db_path, fake_carts):
    result = run("--basket", basket(tmp_path, [EGGS]), "--db", str(db_path), "--clear-cart")

    assert result.exit_code == 2 and "--fill-cart" in result.stderr


def test_without_fill_cart_no_cart_is_filled(tmp_path, db_path, fake_carts):
    result = run("--basket", basket(tmp_path, [EGGS]), "--db", str(db_path))

    assert result.exit_code == 0 and "cart" not in json.loads(result.stdout)["chains"][0]
    assert "address" not in fake_carts and fake_carts["handoffs"] == []


def test_fill_cart_needs_an_address(tmp_path, db_path, fake_carts):
    result = run("--basket", basket(tmp_path, [EGGS]), "--db", str(db_path), "--fill-cart")

    assert result.exit_code == 2 and "cart.address" in result.stderr


def test_fill_cart_needs_the_whole_address(tmp_path, db_path, fake_carts):
    result = run("--basket", basket(tmp_path, [EGGS]), "--db", str(db_path), "--fill-cart", "--city", "באר שבע")

    assert result.exit_code == 2 and "--house-number" in result.stderr


def test_an_unknown_address_is_refused(tmp_path, db_path, monkeypatch):
    from src.cart import runner
    from src.cart.base import AddressError

    def fill_carts(result, address, clear=False):
        raise AddressError("Shufersal doesn't know the street \"אין כזה\"")

    monkeypatch.setattr(runner, "fill_carts", fill_carts)

    result = run("--basket", basket(tmp_path, [EGGS]), "--db", str(db_path), "--fill-cart",
                 "--city", "באר שבע", "--street", "אין כזה", "--house-number", "1")

    assert result.exit_code == 2 and "אין כזה" in result.stderr and result.stdout == ""
