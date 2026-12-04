"""Delivery pricing: a flat rate per route kilometre, plus a priority fee."""

from typing import Any

from app.core.config import get_settings


def price_quote(distance_km: float, priority: str) -> dict[str, Any]:
    """Delivery charge, priority fee and total for a route distance, in rupees.

    The priority fee applies to every non-NORMAL priority. Amounts are rounded
    to whole rupees for display; this is a quote only, no payment is taken.
    """
    settings = get_settings()
    delivery_charge = round(distance_km * settings.delivery_rate_per_km)
    priority_fee = (
        round(delivery_charge * settings.priority_fee_rate)
        if priority != "NORMAL"
        else 0
    )
    return {
        "delivery_charge": float(delivery_charge),
        "priority_fee": float(priority_fee),
        "total_charge": float(delivery_charge + priority_fee),
    }
