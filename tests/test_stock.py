import datetime
from contextlib import contextmanager

import pytest

from src.cart.base import AddressError, CartError
from src.cart.shufersal import ShufersalCart
from src.config import AddressSettings, settings
from src.db.database import DatabaseManager
from src.db.models import BranchModel, PriceRecordModel, ProductModel
from src.optimizer.basket import CountedLine, WeighedLine
from src.stock import checker
from src.stock.checker import check_stock
from tests.test_cart_shufersal import FakeSite

RAMI = BranchModel(chain_id="7290058140886", chain_name="רמי לוי", branch_id="039",
                   branch_name="מרלוג אינטרנט", delivery_enabled=True)
SHUFERSAL = BranchModel(chain_id="7290027600007", chain_name="שופרסל", branch_id="413",
                        branch_name="שופרסל ONLINE", delivery_enabled=True)
TODAY = datetime.date(2026, 11, 3)
ADDRESS = AddressSettings(city="באר שבע", street="יעקב כהן", number="10")

MILK, TUNA = "7290000042015", "7290005287251"
TOMATO_S, TOMATO_R = "shufersal_7290000000022", "rami_levy_100"


def product(barcode, name, weighed=False):
    return ProductModel(barcode=barcode, name=name, manufacturer="", is_private_label=False,
                        is_universal_barcode=not weighed, is_weighted=weighed, unit="g" if weighed else "unit",
                        pack_size=1000.0 if weighed else 1.0)


@pytest.fixture
def db(tmp_path):
    shelves = [(SHUFERSAL, [product(MILK, "חלב 3%"), product(TUNA, "טונה"), product(TOMATO_S, "עגבניה", True)]),
               (RAMI, [product(MILK, "חלב 3%"), product(TOMATO_R, "עגבניה", True)])]
    with DatabaseManager(tmp_path / "shop.db") as manager:
        for branch, products in shelves:
            manager.sync_branch(branch, products, [
                PriceRecordModel(barcode=p.barcode, chain_id=branch.chain_id, branch_id=branch.branch_id,
                                 price=10.0, date=TODAY.isoformat()) for p in products], TODAY.isoformat())
        yield manager


@pytest.fixture
def site(monkeypatch, tmp_path):
    """The fake Shufersal site, opened in place of a guest browser; it sells only the tuna."""
    fake = FakeSite(sold=("P_5287251",))
    opened = []

    @contextmanager
    def guest(adapter):
        opened.append(adapter)
        yield ShufersalCart(fake)

    monkeypatch.setattr(checker, "_guest", guest)
    monkeypatch.setattr(settings.stock, "cache_directory", str(tmp_path / "stock"))
    fake.opened = opened
    return fake


def basket():
    return [CountedLine(item="חלב", barcodes=[MILK], count=1),
            CountedLine(item="טונה", barcodes=[TUNA], count=1),
            WeighedLine(item="עגבניות", barcodes=[TOMATO_R, TOMATO_S], kg=1.0)]


def check(db, lines=None, address=ADDRESS, confirm=lambda q: True, today=TODAY):
    return check_stock(db, lines or basket(), address, confirm=confirm, today=today)


def test_products_a_chain_doesnt_deliver_are_marked_at_that_chain_only(db, site):
    lines, report = check(db)

    assert [line.unavailable for line in lines] == [
        {SHUFERSAL.chain_id: [MILK]},       # Rami Levy still sells the milk
        {},                                 # the tuna is sold
        {SHUFERSAL.chain_id: [TOMATO_S]},   # Rami Levy's tomato is untouched
    ]
    assert report.not_in_stock == []
    assert site.zone == "city=9000&street=5c6d_9000&streetNumber=10"


def test_a_chain_is_asked_only_about_the_barcodes_it_lists(db, site):
    check(db)

    assert sorted(site.asked) == ["P_22", "P_42015", "P_5287251"]


def test_a_line_nothing_can_be_delivered_for_is_kept_marked_and_reported(db, site):
    lines, report = check(db, [CountedLine(item="עגבניה של שופרסל", barcodes=[TOMATO_S], count=1)])

    assert lines[0].unavailable == {SHUFERSAL.chain_id: [TOMATO_S]}
    assert report.not_in_stock == ["עגבניה של שופרסל"]


def test_chains_without_a_checker_are_reported_unchecked(db, site):
    _, report = check(db)

    by_chain = {c.chain_name: c for c in report.chains}
    assert by_chain["רמי לוי"].status == "unchecked"
    assert by_chain["שופרסל"].status == "checked" and by_chain["שופרסל"].asked == 3
    assert [p["name"] for p in by_chain["שופרסל"].unavailable] == ["חלב 3%", "עגבניה"]
    assert by_chain["שופרסל"].unavailable[1]["items"] == ["עגבניות"]
    assert any("stock not checked" in line for line in report.summary_lines())


def test_answers_are_cached_for_the_day_and_address(db, site):
    check(db)
    asked = list(site.asked)

    lines, _ = check(db)

    assert site.asked == asked and len(site.opened) == 1  # no browser the second time
    assert lines[0].unavailable == {SHUFERSAL.chain_id: [MILK]}


@pytest.mark.parametrize("changed", [{"today": TODAY + datetime.timedelta(days=1)},
                                     {"address": AddressSettings(city="באר שבע", street="יעקב כהן", number="12")}])
def test_a_new_day_or_address_asks_again(db, site, changed):
    check(db)

    check(db, **changed)

    assert len(site.asked) == 6 and len(site.opened) == 2


def test_only_products_not_asked_today_are_sent(db, site):
    check(db, [CountedLine(item="טונה", barcodes=[TUNA], count=1)])

    check(db)

    assert sorted(site.asked) == ["P_22", "P_42015", "P_5287251"]


def test_an_inferred_address_is_confirmed_once_and_reported(db, site):
    questions = []

    _, report = check(db, address=AddressSettings(city="באר שבע", street="כהנ יעקב", number="10"),
                      confirm=lambda q: questions.append(q) or True)

    assert len(questions) == 1 and "כהנ יעקב" in questions[0]
    assert report.confirmed_addresses() == {"כהן יעקב 10, באר שבע"}


def test_a_declined_or_unknown_address_is_an_address_error(db, site):
    with pytest.raises(AddressError, match="wasn't confirmed"):
        check(db, address=AddressSettings(city="באר שבע", street="כהנ יעקב", number="10"), confirm=lambda q: False)
    with pytest.raises(AddressError, match="street"):
        check(db, address=AddressSettings(city="באר שבע", street="אין כזה", number="1"))


def test_a_failed_check_keeps_the_chains_products(db, site, monkeypatch):
    @contextmanager
    def broken(adapter):
        raise CartError("Shufersal answered 500")
        yield

    monkeypatch.setattr(checker, "_guest", broken)

    lines, report = check(db)

    assert all(line.unavailable == {} for line in lines)
    assert [c.status for c in report.chains if c.chain_name == "שופרסל"] == ["error"]


def test_the_standalone_command_prints_a_checked_basket_the_optimizer_reads(tmp_path, monkeypatch):
    import json

    from typer.testing import CliRunner

    from src.cli.common import LINES
    from src.stock import __main__ as command
    from src.stock.checker import ChainStock, StockReport

    def fake_check(db, lines, address):
        marked = [line.model_copy(update={"unavailable": {SHUFERSAL.chain_id: [MILK]}}) if line.item == "חלב" else line
                  for line in lines]
        return marked, StockReport([ChainStock(SHUFERSAL.chain_id, "שופרסל", "checked", "כהן יעקב 10, באר שבע",
                                               asked=2, unavailable=[{"barcode": MILK, "name": "חלב 3%",
                                                                      "items": ["חלב"]}])])

    monkeypatch.setattr(command, "check_stock", fake_check)
    with DatabaseManager(tmp_path / "shop.db"):
        pass
    basket_file = tmp_path / "basket.json"
    basket_file.write_text(json.dumps([{"kind": "counted", "item": "חלב", "barcodes": [MILK], "count": 1},
                                       {"kind": "counted", "item": "טונה", "barcodes": [TUNA], "count": 1}],
                                      ensure_ascii=False), encoding="utf-8")
    report_file = tmp_path / "report.json"

    result = CliRunner().invoke(command.app, ["--basket", str(basket_file), "--db", str(tmp_path / "shop.db"),
                                              "--city", "באר שבע", "--street", "יעקב כהן", "--house-number", "10",
                                              "--report", str(report_file)])

    assert result.exit_code == 0
    checked = json.loads(result.stdout)
    assert checked == [{"kind": "counted", "item": "חלב", "barcodes": [MILK], "count": 1,
                        "unavailable": {SHUFERSAL.chain_id: [MILK]}},
                       {"kind": "counted", "item": "טונה", "barcodes": [TUNA], "count": 1}]
    assert LINES.validate_python(checked)[0].unavailable == {SHUFERSAL.chain_id: [MILK]}
    assert "Not sold there: חלב 3%" in result.stderr
    assert json.loads(report_file.read_text(encoding="utf-8"))["chains"][0]["status"] == "checked"
