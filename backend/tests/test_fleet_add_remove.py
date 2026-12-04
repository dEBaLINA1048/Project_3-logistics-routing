"""Adding and removing drivers and trucks, and how that affects order assignment."""

import pytest
from fastapi.testclient import TestClient

from app.api.v1.endpoints import orders as order_endpoints
from app.db.models import DriverRecord, TripRecord
from tests.fleet_helpers import make_mother_hub
from tests.test_hub_assignment import ADDRESS, load_demo_hubs, unresolvable
from tests.test_orders_api import fake_road_route, reserve_order_id

HUB = "FAC-WB-003"


def driver_body(name: str = "Ravi Das", phone: str = "9876512340", **extra) -> dict:
    return {"name": name, "phone": phone, "licence_number": "WB-LIC-1", "experience_years": 4,
            "rating": 4.2, "status": "on_duty", "home_hub_id": HUB, **extra}


def truck_body(reg: str = "WB-12-AB-1234", **extra) -> dict:
    return {"registration_number": reg, "vehicle_type": "truck", "status": "idle", "home_hub_id": HUB, **extra}


@pytest.fixture
def fleet_client(mysql_client: TestClient, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    load_demo_hubs(mysql_client)
    unresolvable(monkeypatch)
    monkeypatch.setattr(order_endpoints, "road_route", fake_road_route)
    monkeypatch.setattr(
        order_endpoints, "road_routes",
        lambda s, d: [{**fake_road_route(s, d), "source": "OSRM"}],
    )
    return mysql_client


def order(client: TestClient):
    return client.post("/api/orders", json={
        "order_id": reserve_order_id(client), "customer_name": "Test Customer",
        "mobile_number": "9876543210", "customer_address": ADDRESS, "priority": "URGENT"})


def pair(client: TestClient) -> tuple[str, str]:
    truck = client.post("/api/v1/trucks", json=truck_body()).json()
    driver = client.post("/api/v1/drivers", json=driver_body(truck_id=truck["id"]))
    assert driver.status_code == 201, driver.text
    return driver.json()["id"], truck["id"]


def test_add_driver_to_an_unassigned_truck_links_both_ways(fleet_client: TestClient) -> None:
    driver_id, truck_id = pair(fleet_client)
    trucks = {t["id"]: t for t in fleet_client.get("/api/v1/trucks").json()}
    drivers = {d["id"]: d for d in fleet_client.get("/api/v1/drivers").json()}
    assert trucks[truck_id]["driver_id"] == driver_id
    assert drivers[driver_id]["truck_id"] == truck_id
    assert drivers[driver_id]["home_hub_id"] == HUB


def test_add_needs_a_real_home_hub(fleet_client: TestClient) -> None:
    body = driver_body()
    del body["home_hub_id"]
    assert fleet_client.post("/api/v1/drivers", json=body).status_code == 422
    assert fleet_client.post("/api/v1/drivers", json=driver_body(home_hub_id="FAC-NOPE")).status_code == 422
    assert fleet_client.post("/api/v1/trucks", json=truck_body(home_hub_id="FAC-NOPE")).status_code == 422


def test_driver_and_truck_must_share_a_hub_and_not_be_taken(fleet_client: TestClient) -> None:
    _driver_id, truck_id = pair(fleet_client)
    taken = fleet_client.post("/api/v1/drivers", json=driver_body("Second", "9876512341", truck_id=truck_id))
    assert taken.status_code == 409
    other = fleet_client.post("/api/v1/trucks", json=truck_body("WB-12-ZZ-9999", home_hub_id="FAC-WB-001")).json()
    wrong_hub = fleet_client.post("/api/v1/drivers", json=driver_body("Third", "9876512342", truck_id=other["id"]))
    assert wrong_hub.status_code == 409
    assert fleet_client.post("/api/v1/drivers", json=driver_body("Fourth", "9876512343", truck_id="nope")).status_code == 404


def test_removed_driver_is_hidden_and_his_truck_stays_unassigned(fleet_client: TestClient) -> None:
    driver_id, truck_id = pair(fleet_client)
    response = fleet_client.delete(f"/api/v1/drivers/{driver_id}")
    assert response.status_code == 200
    assert driver_id not in [d["id"] for d in fleet_client.get("/api/v1/drivers").json()]
    truck = next(t for t in fleet_client.get("/api/v1/trucks").json() if t["id"] == truck_id)
    assert truck["driver_id"] is None and truck["home_hub_id"] == HUB
    # The row is kept (soft remove), so history survives.
    with fleet_client.app.state.fleet_store.sessions() as session:
        assert session.get(DriverRecord, driver_id).is_removed is True
    assert fleet_client.delete(f"/api/v1/drivers/{driver_id}").status_code == 404
    # A new driver can be added to the unassigned truck.
    new = fleet_client.post("/api/v1/drivers", json=driver_body("New Man", "9876512399", truck_id=truck_id))
    assert new.status_code == 201


def test_removed_truck_frees_its_driver_link(fleet_client: TestClient) -> None:
    driver_id, truck_id = pair(fleet_client)
    assert fleet_client.delete(f"/api/v1/trucks/{truck_id}").status_code == 200
    assert truck_id not in [t["id"] for t in fleet_client.get("/api/v1/trucks").json()]
    driver = next(d for d in fleet_client.get("/api/v1/drivers").json() if d["id"] == driver_id)
    assert driver["truck_id"] is None
    assert fleet_client.delete(f"/api/v1/trucks/{truck_id}").status_code == 404


def test_cannot_remove_while_on_an_order(fleet_client: TestClient) -> None:
    driver_id, truck_id = pair(fleet_client)
    placed = order(fleet_client)
    assert placed.status_code == 201, placed.text
    assert placed.json()["assigned_driver_id"] == driver_id
    for path in (f"/api/v1/drivers/{driver_id}", f"/api/v1/trucks/{truck_id}"):
        blocked = fleet_client.delete(path)
        assert blocked.status_code == 409
        assert "active order or trip" in blocked.json()["detail"]
    assert driver_id in [d["id"] for d in fleet_client.get("/api/v1/drivers").json()]


def test_cannot_remove_while_on_an_active_trip(fleet_client: TestClient) -> None:
    driver_id, truck_id = pair(fleet_client)
    with fleet_client.app.state.fleet_store.sessions.begin() as session:
        session.add(TripRecord(id="TRP-X", driver_id=driver_id, truck_id=truck_id, source="A",
                               destination="B", route_name="R", status="in_progress",
                               parcels_total=2, parcels_delivered=0))
    assert fleet_client.delete(f"/api/v1/drivers/{driver_id}").status_code == 409
    assert fleet_client.delete(f"/api/v1/trucks/{truck_id}").status_code == 409


def test_unassigned_truck_and_removed_driver_are_never_used_for_orders(fleet_client: TestClient) -> None:
    # An idle truck with no driver, and an on-duty driver with no truck: nothing to send.
    fleet_client.post("/api/v1/trucks", json=truck_body())
    fleet_client.post("/api/v1/drivers", json=driver_body())
    response = order(fleet_client)
    assert response.status_code == 409


def test_removed_pair_is_not_picked(fleet_client: TestClient) -> None:
    driver_id, truck_id = pair(fleet_client)
    fleet_client.delete(f"/api/v1/drivers/{driver_id}")
    response = order(fleet_client)
    assert response.status_code == 409
    # Add a new driver to the same truck and the hub serves orders again.
    new = fleet_client.post("/api/v1/drivers", json=driver_body("Replacement", "9876512388", truck_id=truck_id)).json()
    placed = order(fleet_client)
    assert placed.status_code == 201, placed.text
    assert placed.json()["assigned_driver_id"] == new["id"]
    assert placed.json()["assigned_truck_id"] == truck_id


def test_removed_rows_keep_old_orders_readable(fleet_client: TestClient) -> None:
    driver_id, _ = pair(fleet_client)
    placed = order(fleet_client).json()
    fleet_client.patch(f"/api/orders/{placed['order_id']}/status", json={"order_status": "DELIVERED"})
    assert fleet_client.delete(f"/api/v1/drivers/{driver_id}").status_code == 200
    orders = fleet_client.get("/api/orders").json()
    assert any(o["order_id"] == placed["order_id"] and o["assigned_driver_id"] == driver_id for o in orders)


def test_demo_mode_cannot_add_or_remove(client: TestClient) -> None:
    assert client.post("/api/v1/drivers", json=driver_body()).status_code == 503
    assert client.delete("/api/v1/drivers/DRV-001").status_code == 503
    assert client.delete("/api/v1/trucks/TRK-001").status_code == 503


def deliver(client: TestClient, order_id: str) -> None:
    for status in ("IN_TRANSIT", "DELIVERED"):
        assert client.patch(f"/api/orders/{order_id}/status", json={"order_status": status}).status_code == 200


def test_driver_profile_counts_only_delivered_orders(fleet_client: TestClient) -> None:
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import update
    from app.db.models import OrderRecord

    driver_id, _truck = pair(fleet_client)
    empty = fleet_client.get(f"/api/v1/drivers/{driver_id}/profile").json()
    assert empty["total_deliveries"] == 0 and empty["on_time_percent"] is None and empty["recent_orders"] == []

    first = order(fleet_client).json()
    # Still on its way: not counted yet.
    assert fleet_client.get(f"/api/v1/drivers/{driver_id}/profile").json()["total_deliveries"] == 0
    deliver(fleet_client, first["order_id"])
    profile = fleet_client.get(f"/api/v1/drivers/{driver_id}/profile").json()
    assert profile["total_deliveries"] == 1
    assert profile["total_distance_km"] == round(first["route_distance_km"], 1)
    assert profile["this_month_deliveries"] == 1 and profile["last_month_deliveries"] == 0
    assert profile["co2_this_month_kg"] > 0
    assert profile["on_time_percent"] == 100  # delivered seconds after it was placed
    listed = profile["recent_orders"][0]
    assert listed["order_id"] == first["order_id"] and listed["customer_name"] == "Test Customer"
    assert listed["from_hub"] == first["mother_hub_name"]
    assert profile["best_in_hub"] is True

    # Make it late and a month old: on-time drops to 0 and it counts as last month.
    long_ago = datetime.now(timezone.utc) - timedelta(days=40)
    with fleet_client.app.state.fleet_store.sessions.begin() as session:
        session.execute(
            update(OrderRecord).where(OrderRecord.order_id == first["order_id"]).values(
                created_at=long_ago - timedelta(hours=20), updated_at=long_ago
            )
        )
    later = fleet_client.get(f"/api/v1/drivers/{driver_id}/profile").json()
    assert later["on_time_percent"] == 0
    assert later["this_month_deliveries"] == 0
    assert later["recent_orders"][0]["minutes_taken"] >= 20 * 60 - 1


def test_driver_profile_unknown_driver_and_demo_mode(fleet_client: TestClient, client: TestClient) -> None:
    assert fleet_client.get("/api/v1/drivers/nope/profile").status_code == 404
    demo = client.get("/api/v1/drivers/DRV-001/profile")
    assert demo.status_code == 200 and demo.json()["total_deliveries"] == 0
    assert client.get("/api/v1/drivers/nope/profile").status_code == 404
