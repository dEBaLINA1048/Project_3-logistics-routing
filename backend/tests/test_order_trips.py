"""Starting an order gives its driver a trip; finishing either one finishes the other."""

import pytest
from fastapi.testclient import TestClient

from app.api.v1.endpoints import orders as order_endpoints
from tests.test_orders_api import fake_road_route, reserve_order_id, setup_hubs


def place_order(client: TestClient, monkeypatch: pytest.MonkeyPatch, priority: str = "NORMAL") -> dict:
    setup_hubs(client)
    monkeypatch.setattr(order_endpoints, "road_route", fake_road_route)
    response = client.post(
        "/api/orders",
        json={"order_id": reserve_order_id(client), "customer_name": "Trip Customer",
              "mobile_number": "9876543230", "customer_address": "Park Street", "priority": priority},
    )
    assert response.status_code == 201, response.text
    return response.json()


def set_status(client: TestClient, order_id: str, status: str):
    return client.patch(f"/api/orders/{order_id}/status", json={"order_status": status})


def trip_of(client: TestClient, trip_id: str) -> dict:
    return next(t for t in client.get("/api/v1/trips").json() if t["id"] == trip_id)


def truck_status(client: TestClient, truck_id: str) -> str:
    return next(t for t in client.get("/api/v1/trucks").json() if t["id"] == truck_id)["status"]


def test_starting_an_order_creates_the_drivers_trip(mysql_client: TestClient, monkeypatch) -> None:
    order = place_order(mysql_client, monkeypatch)
    assert order["trip_id"] is None

    started = set_status(mysql_client, order["order_id"], "IN_TRANSIT").json()

    trip = trip_of(mysql_client, started["trip_id"])
    assert trip["driver_id"] == order["assigned_driver_id"]
    assert trip["truck_id"] == order["assigned_truck_id"]
    assert trip["status"] == "in_progress"
    assert trip["tracking_code"] == order["order_id"]
    assert (trip["parcels_total"], trip["parcels_delivered"]) == (1, 0)
    assert trip["source"] == "Mother Kolkata"
    assert trip["destination"] == order["customer_address"]
    assert "Local Station" in trip["route_name"]  # the sub-hub the order goes through
    assert trip["estimated_travel_time_minutes"] == order["estimated_travel_time_minutes"]
    assert truck_status(mysql_client, order["assigned_truck_id"]) == "on_road"


def test_driver_handing_over_the_parcel_delivers_the_order(mysql_client: TestClient, monkeypatch) -> None:
    order = place_order(mysql_client, monkeypatch, "URGENT")
    trip_id = set_status(mysql_client, order["order_id"], "IN_TRANSIT").json()["trip_id"]

    delivered = mysql_client.post(f"/api/v1/trips/{trip_id}/deliver", json={"pref": "fastest", "co2_saved_kg": 0})

    assert delivered.status_code == 200
    assert delivered.json()["status"] == "completed"
    assert mysql_client.get(f"/api/orders/{order['order_id']}").json()["order_status"] == "DELIVERED"
    assert truck_status(mysql_client, order["assigned_truck_id"]) == "idle"


def test_delivering_or_cancelling_the_order_closes_the_trip(mysql_client: TestClient, monkeypatch) -> None:
    order = place_order(mysql_client, monkeypatch)
    trip_id = set_status(mysql_client, order["order_id"], "IN_TRANSIT").json()["trip_id"]

    assert set_status(mysql_client, order["order_id"], "CANCELLED").status_code == 200

    assert trip_of(mysql_client, trip_id)["status"] == "cancelled"
    assert truck_status(mysql_client, order["assigned_truck_id"]) == "idle"


def test_finished_orders_cannot_be_reopened(mysql_client: TestClient, monkeypatch) -> None:
    order = place_order(mysql_client, monkeypatch)
    assert set_status(mysql_client, order["order_id"], "DELIVERED").status_code == 200

    reopened = set_status(mysql_client, order["order_id"], "ASSIGNED")

    assert reopened.status_code == 409
    assert mysql_client.get(f"/api/orders/{order['order_id']}").json()["order_status"] == "DELIVERED"
