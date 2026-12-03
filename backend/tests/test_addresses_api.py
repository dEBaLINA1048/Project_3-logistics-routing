"""Address suggestions, catalogue-only orders, and the delivery/tier-plan fixes."""

import pytest
from fastapi.testclient import TestClient

from app.api.v1.endpoints import orders as order_endpoints
from app.services.address_catalog import (
    AddressNotFoundError,
    resolve_address,
    search_addresses,
)
from tests.test_orders_api import fake_road_routes, reserve_order_id, setup_hubs

CATALOGUE = [
    {"id": "A1", "name": "Park Street", "full_address": "Park Street, Kolkata, West Bengal 700016", "pincode": "700016"},
    {"id": "A2", "name": "Park Circus", "full_address": "Park Circus, Kolkata, West Bengal 700017", "pincode": "700017"},
    {"id": "A3", "name": "Camac Street", "full_address": "Camac Street, Park Street, Kolkata, West Bengal 700017", "pincode": "700017"},
    {"id": "A4", "name": "Patuli", "full_address": "Patuli, Kolkata, West Bengal 700094", "pincode": "700094"},
]


def test_partial_text_suggests_full_addresses_best_match_first() -> None:
    names = [record["name"] for record in search_addresses(CATALOGUE, "Par")]
    assert names[:2] == ["Park Circus", "Park Street"]
    assert "Camac Street" in names  # it is in the Park Street area
    assert "Patuli" not in names
    assert [r["name"] for r in search_addresses(CATALOGUE, "park st")] == ["Park Street", "Camac Street"]
    assert [r["name"] for r in search_addresses(CATALOGUE, "700094")] == ["Patuli"]
    assert search_addresses(CATALOGUE, "   ") == []


def test_only_catalogue_addresses_resolve() -> None:
    assert resolve_address(CATALOGUE, "park street")["id"] == "A1"
    assert resolve_address(CATALOGUE, "Park Street, Kolkata, West Bengal 700016")["id"] == "A1"
    assert resolve_address(CATALOGUE, "anything", "A4")["name"] == "Patuli"
    with pytest.raises(AddressNotFoundError):
        resolve_address(CATALOGUE, "Par")  # vague text is never guessed
    with pytest.raises(AddressNotFoundError):
        resolve_address(CATALOGUE, "", "missing-id")


def test_suggestion_endpoint_works_in_demo_mode(client: TestClient) -> None:
    response = client.get("/api/addresses", params={"q": "Par"})
    assert response.status_code == 200
    suggestions = response.json()
    assert suggestions[0]["name"].startswith("Park")
    assert {"Park Street", "Park Circus"} <= {s["name"] for s in suggestions}
    first = suggestions[0]
    assert -90 <= first["latitude"] <= 90 and first["full_address"].endswith(first["pincode"])
    assert client.get(f"/api/addresses/{first['id']}").json() == first
    assert client.get("/api/addresses/ADDR-NOPE").status_code == 404


def test_order_uses_catalogue_coordinates_and_full_address(
    mysql_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, _, driver_id, _ = setup_hubs(mysql_client)
    monkeypatch.setattr(order_endpoints, "road_routes", fake_road_routes)
    park_street = mysql_client.get("/api/addresses", params={"q": "Park Street"}).json()[0]

    response = mysql_client.post(
        "/api/orders",
        json={
            "order_id": reserve_order_id(mysql_client),
            "customer_name": "Catalogue Customer",
            "mobile_number": "98765 43222",
            "customer_address": "whatever the box showed",
            "address_id": park_street["id"],
            "priority": "URGENT",
        },
    )

    assert response.status_code == 201
    order = response.json()
    assert order["customer_address"] == park_street["full_address"]
    assert (order["customer_latitude"], order["customer_longitude"]) == (
        park_street["latitude"],
        park_street["longitude"],
    )
    assert order["order_id"].startswith("ORD-")
    assert order["assigned_driver_id"] == driver_id
    assert order["mobile_number"] == "9876543222"
    assert order["order_status"] == "ASSIGNED"


def test_delivery_assignment_uses_an_idle_truck_not_one_on_the_road(
    mysql_client: TestClient,
) -> None:
    driver = mysql_client.post(
        "/api/v1/drivers",
        json={"name": "Hub Driver", "phone": "9876500001", "licence_number": "L-1",
              "experience_years": 3, "rating": 4.5, "status": "on_duty"},
    ).json()
    for status in ("on_road", "idle"):
        mysql_client.post(
            "/api/v1/trucks",
            json={"registration_number": f"WB-{status}", "vehicle_type": "van",
                  "Payload": 900, "status": status},
        )
    mysql_client.post(
        "/api/v1/facilities",
        json={"name": "Origin", "code": "O", "facility_type": "Mother Hub", "tier": 1,
              "district": "Kolkata", "city": "Kolkata", "address": "Origin", "pincode": "700001",
              "latitude": 22.5, "longitude": 88.3},
    )

    trip = mysql_client.post(
        "/api/v1/trips/deliveries",
        json={"source": "Kolkata", "destination": "Kolkata", "parcels_total": 2},
    )

    assert trip.status_code == 201
    trucks = {t["id"]: t for t in mysql_client.get("/api/v1/trucks").json()}
    assert trip.json()["driver_id"] == driver["id"]
    assert trucks[trip.json()["truck_id"]]["status"] == "idle"


def test_tier_plan_hands_off_at_the_facility_nearest_the_destination(client: TestClient) -> None:
    # Origin Dankuni (tier 1) to Jalpaiguri (tier 3): no sub-hub near Kolkata should be picked.
    response = client.post(
        "/routes/tier-plan",
        json={"origin_facility_id": "FAC-WB-001", "destination_facility_id": "FAC-WB-502",
              "destination_tier": 3},
    )
    assert response.status_code == 200, response.text
    assert [step["facility_id"] for step in response.json()["steps"]] == ["FAC-WB-001", "FAC-WB-502"]
