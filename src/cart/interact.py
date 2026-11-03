"""
Talking to the shopper on the terminal, shared by the stock check (src/stock/)
and cart filling (src/cart/runner.py). Everything goes to stderr, since stdout
carries the JSON output.
"""
import sys
from typing import Callable, Collection, List

from src.cart.base import AddressError

Notify = Callable[[str], None]
# Asks the shopper a yes/no question.
Confirm = Callable[[str], bool]


def confirm_address(chain_name: str, label: str, notes: List[str], confirm: Confirm,
                    confirmed: Collection[str] = ()) -> None:
    """An address inferred from one the site doesn't know (`notes`) is used only
    if the shopper says so. One already confirmed in this run isn't asked again."""
    if notes and label not in confirmed and not confirm(
            f"{chain_name}: {'; '.join(notes)}. Deliver to {label}? [y/N] "):
        raise AddressError(f"Delivery to {label} wasn't confirmed")


def ask(question: str) -> bool:
    # No answer (or no terminal) means no.
    sys.stderr.buffer.write(question.encode("utf-8"))
    sys.stderr.flush()
    answer = sys.stdin.readline().strip().lower()
    return answer in ("y", "yes", "כ", "כן")


def to_stderr(message: str) -> None:
    # UTF-8 regardless of the console's code page, as the CLI writes its JSON.
    sys.stderr.buffer.write((message + "\n").encode("utf-8"))
    sys.stderr.flush()
