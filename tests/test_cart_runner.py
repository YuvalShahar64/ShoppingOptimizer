from src.cart.base import CartLine
from src.cart.runner import Handoff, _report_after_login

HANDOFF = Handoff(chain_label="Shufersal", chain_name="שופרסל", url="https://example", storage_state={},
                  items={"P_60880": "ספגטי", "P_42015": "חלב"})


def report(lines):
    messages = []
    _report_after_login(HANDOFF, lines, messages.append)
    return messages


def test_after_login_out_of_stock_items_are_named():
    messages = report([CartLine("P_60880", 2, 13.0, True), CartLine("P_42015", 1, 0.0, False),
                       CartLine("P_99", 1, 4.0, False)])

    assert len(messages) == 1 and "חלב" in messages[0] and "ספגטי" not in messages[0]


def test_after_login_all_in_stock():
    messages = report([CartLine("P_60880", 2, 13.0, True), CartLine("P_42015", 1, 6.41, True)])

    assert "in stock" in messages[0]
