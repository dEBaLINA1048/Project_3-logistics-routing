"""Delivery pricing unit tests: rate per kilometre plus the priority fee."""

import pytest

from app.services.pricing import price_quote


def test_normal_order_pays_only_the_distance_charge() -> None:
    quote = price_quote(20.0, "NORMAL")
    assert quote["delivery_charge"] == 160.0
    assert quote["priority_fee"] == 0.0
    assert quote["total_charge"] == 160.0


def test_priority_order_adds_a_thirty_percent_fee() -> None:
    quote = price_quote(10.0, "URGENT")
    assert quote["delivery_charge"] == 80.0
    assert quote["priority_fee"] == 24.0
    assert quote["total_charge"] == 104.0


def test_amounts_are_rounded_to_whole_rupees() -> None:
    quote = price_quote(1.23, "NORMAL")
    assert quote["delivery_charge"] == 10.0
    assert quote["total_charge"] == 10.0


def test_the_rates_come_from_the_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DELIVERY_RATE_PER_KM", "10")
    monkeypatch.setenv("PRIORITY_FEE_RATE", "0.5")
    quote = price_quote(10.0, "URGENT")
    assert quote["delivery_charge"] == 100.0
    assert quote["priority_fee"] == 50.0
    assert quote["total_charge"] == 150.0
