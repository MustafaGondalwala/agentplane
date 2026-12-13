"""What a ride costs."""

from __future__ import annotations

UNLOCK_FEE_CENTS = 100
PER_MINUTE_CENTS = 15
DAILY_CAP_CENTS = 1800


def ride_price(minutes: int, *, electric: bool) -> int:
    """Unlock fee plus minutes, never above the daily cap."""
    rate = PER_MINUTE_CENTS * (2 if electric else 1)
    return min(UNLOCK_FEE_CENTS + rate * minutes, DAILY_CAP_CENTS)


def apply_voucher(price_cents: int, percent_off: int) -> int:
    """Take a promotional discount off a price."""
    if not 0 <= percent_off <= 100:
        raise ValueError("percent_off must be between 0 and 100")
    return price_cents - price_cents * percent_off // 100


def late_penalty(hours_over: int) -> int:
    """Surcharge for a bike kept longer than a day."""
    return 500 * max(0, hours_over)
