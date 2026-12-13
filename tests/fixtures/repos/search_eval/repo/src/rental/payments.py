"""Charging riders."""

from __future__ import annotations


class CardDeclinedError(Exception):
    """The bank refused the charge."""


def charge(card_token: str, amount_cents: int, attempts: int = 3) -> str:
    """Charge a saved card, retrying a few times when the gateway times out."""
    for _ in range(attempts):
        receipt = _gateway_call(card_token, amount_cents)
        if receipt:
            return receipt
    raise CardDeclinedError(f"gave up after {attempts} attempts")


def refund(receipt: str, reason: str) -> str:
    """Give money back and keep the reason for the audit trail."""
    return f"refund:{receipt}:{reason}"


def _gateway_call(card_token: str, amount_cents: int) -> str:
    return f"ok:{card_token}:{amount_cents}" if card_token else ""
