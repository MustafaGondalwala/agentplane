"""Messages sent to riders."""

from __future__ import annotations


def low_battery_warning(percent: int) -> str | None:
    """Tell the rider of an e-bike to dock soon."""
    return "Battery low, please dock soon" if percent < 15 else None


def receipt_email(address: str, amount_cents: int) -> dict[str, str]:
    """The mail sent after payment."""
    total = f"{amount_cents / 100:.2f}"
    return {"to": address, "subject": "Your ride receipt", "body": f"Total {total}"}


def quiet_hours(hour: int) -> bool:
    """No push messages between ten at night and seven in the morning."""
    return hour >= 22 or hour < 7
