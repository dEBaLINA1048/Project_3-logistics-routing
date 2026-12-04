"""Order generation, priority assignment, and route persistence tests."""

from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.api.v1.endpoints import orders as order_endpoints
from app.db.models import TripRecord
from app.db.postgres import sync_hubs_from_facilities
from app.services import order_routing
from app.services.geocoding import AddressGeocodingError, GeocoderUnavailableError
from app.services.order_routing import RoadRouteUnavailableError


def add_facility(
    client: TestClient, name: str, tier: int, latitude: float, longitude: float
) -> str:
    facility_type = "Fulfilment Centre" if tier == 1 else "Delivery Station"
    response = client.post(
        "/api/v1/facilities",
        json={
            "name": name,
            "code": name[:12],
            "facility_type": facility_type,
            "tier": tier,
            "district": "Kolkata",
            "city": name,
            "address": f"{name} address",
            "pincode": "700001",
            "latitude": latitude,
            "longitude": longitude,
        },
    )
    assert response.status_code == 201
    return response.json()["id"]


def setup_hubs(
    client: TestClient,
    *,
    available_driver: bool = True,
    available_truck: bool = True,
) -> tuple[str, str, str | None, str | None]:
    mother = add_facility(client, "Mother Kolkata", 1, 22.50, 88.30)
    add_facility(client, "Remote Mother Hub", 1, 22.56, 88.80)
    subhub = add_facility(client, "Local Station", 3, 22.55, 88.35)
    sync_hubs_from_facilities(client.app.state.fleet_store.sessions)
    driver_id = None
    truck_id = None
    if available_driver:
        response = client.post(
            "/api/v1/drivers",
            json={
                "name": "Available Order Driver",
                "phone": "9876543200",
                "licence_number": "TEST-LIC-001",
                "experience_years": 5,
                "rating": 4.7,
                "status": "on_duty",
                "home_hub_id": mother,
            },
        )
        assert response.status_code == 201
        driver_id = response.json()["id"]
        truck = client.post(
            "/api/v1/trucks",
            json={
                "registration_number": "WB-TEST-TRK-001",
                "vehicle_type": "van",
                "Payload": 1200,
                "status": "idle" if available_truck else "garage",
                "driver_id": driver_id,
                "home_hub_id": mother,
            },
        )
        assert truck.status_code == 201
        truck_id = truck.json()["id"]
    return f"mother-{mother}", f"sub-{subhub}", driver_id, truck_id




def fake_road_route(source: tuple[float, float], destination: tuple[float, float]):
    return {
        "distance_km": 10.0,
        "posted_speed_travel_time_minutes": 15.0,
        "geometry": [list(source), [22.53, 88.33], list(destination)],
    }


def fake_road_routes(
    source: tuple[float, float], destination: tuple[float, float]
) -> list[dict[str, Any]]:
    return [
        {
            "distance_km": distance,
            "posted_speed_travel_time_minutes": duration,
            "geometry": [list(source), [22.53, 88.33 + index / 100], list(destination)],
            "source": "OSRM",
        }
        for index, (distance, duration) in enumerate(
            ((10.0, 15.0), (12.0, 20.0), (11.0, 17.0))
        )
    ]


def test_road_route_falls_back_to_osrm_when_local_graph_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    def missing_local_graph(*_args: object, **_kwargs: object) -> None:
        raise FileNotFoundError("No imported road graph.")

    def osrm_response(url: str, **kwargs: Any) -> httpx.Response:
        calls.append((url, kwargs["params"]))
        return httpx.Response(
            200,
            request=httpx.Request("GET", url),
            json={
                "routes": [
                    {
                        "distance": 12500,
                        "duration": 900,
                        "geometry": {
                            "coordinates": [[88.3, 22.5], [88.4, 22.6]]
                        },
                    }
                ]
            },
        )

    monkeypatch.setenv("ROUTING_URL", "https://routing.example/route/v1/driving")
    monkeypatch.setattr(
        order_routing, "find_osm_route_in_database", missing_local_graph
    )
    monkeypatch.setattr(
        order_routing, "find_osm_alternative_routes_in_database", missing_local_graph
    )
    monkeypatch.setattr(order_routing.httpx, "get", osrm_response)

    route = order_routing.road_route((22.5, 88.3), (22.6, 88.4))

    assert calls[0][0] == (
        "https://routing.example/route/v1/driving/88.3,22.5;88.4,22.6"
    )
    assert calls[0][1] == {
        "overview": "full",
        "geometries": "geojson",
        "steps": "false",
    }
    assert route == {
        "distance_km": 12.5,
        "posted_speed_travel_time_minutes": 15,
        "geometry": [[22.5, 88.3], [22.6, 88.4]],
        "source": "OSRM",
    }


def test_road_routes_returns_actual_osrm_alternatives(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    def missing_local_graph(*_args: object, **_kwargs: object) -> None:
        raise FileNotFoundError("No imported road graph.")

    def osrm_response(url: str, **kwargs: Any) -> httpx.Response:
        calls.append((url, kwargs["params"]))
        return httpx.Response(
            200,
            request=httpx.Request("GET", url),
            json={
                "routes": [
                    {
                        "distance": distance,
                        "duration": duration,
                        "geometry": {
                            "coordinates": [
                                [88.3, 22.5],
                                [88.4, 22.6 + index / 100],
                            ]
                        },
                    }
                    for index, (distance, duration) in enumerate(
                        ((10000, 900), (11000, 1020), (12000, 1080))
                    )
                ]
            },
        )

    monkeypatch.setenv("ROUTING_URL", "https://routing.example/route/v1/driving")
    monkeypatch.setattr(
        order_routing, "find_osm_route_in_database", missing_local_graph
    )
    monkeypatch.setattr(
        order_routing, "find_osm_alternative_routes_in_database", missing_local_graph
    )
    monkeypatch.setattr(order_routing.httpx, "get", osrm_response)

    routes = order_routing.road_routes((22.5, 88.3), (22.6, 88.4))

    assert len(routes) == 3
    assert [route["distance_km"] for route in routes] == [10, 11, 12]
    assert [route["posted_speed_travel_time_minutes"] for route in routes] == [
        15,
        17,
        18,
    ]
    assert calls[0][1]["alternatives"] == "3"


def reserve_order_id(client: TestClient) -> str:
    response = client.post("/api/orders/generate", json={})
    assert response.status_code == 201
    return response.json()["order_id"]


def test_normal_order_uses_nearest_mother_subhub_and_saved_road_route(
    mysql_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    mother_id, subhub_id, driver_id, truck_id = setup_hubs(mysql_client)
    monkeypatch.setattr(order_endpoints, "road_route", fake_road_route)
    order_id = reserve_order_id(mysql_client)

    response = mysql_client.post(
        "/api/orders",
        json={
            "order_id": order_id,
            "customer_name": "Test Customer",
            "mobile_number": "9876543210",
            "customer_address": "Park Street",
            "priority": "NORMAL",
        },
    )

    assert response.status_code == 201
    order = response.json()
    assert order["order_id"] == order_id
    assert order["mother_hub_id"] == mother_id
    assert order["mother_hub_distance_km"] > 0
    assert order["subhub_id"] == subhub_id
    assert order["route_type"] == "STANDARD"
    assert order["route_distance_km"] == 20
    assert len(order["route_coordinates"]) == 5
    assert order["customer_name"] == "Test Customer"
    assert order["mobile_number"] == "9876543210"
    assert order["assigned_driver_id"] == driver_id
    assert order["assigned_driver_name"] == "Available Order Driver"
    assert order["assigned_truck_id"] == truck_id
    assert order["assigned_truck_registration_number"] == "WB-TEST-TRK-001"
    assert len(order["route_options"]) == 1

    route = mysql_client.get(f"/api/orders/{order_id}/route")
    assert route.status_code == 200
    assert len(route.json()["route_options"]) == 1
    assert route.json()["route_options"][0]["distance_km"] == 20
    assert [stop["stop_type"] for stop in route.json()["stops"]] == [
        "MOTHER_HUB",
        "SUBHUB",
        "CUSTOMER",
    ]
    assert route.json()["source"] == "OSM"


def test_order_requires_an_available_on_duty_driver(mysql_client: TestClient) -> None:
    mother_hub, *_ = setup_hubs(mysql_client, available_driver=False)
    inactive_driver = mysql_client.post(
        "/api/v1/drivers",
        json={
            "name": "Off Duty Driver",
            "phone": "9876543219",
            "licence_number": "TEST-LIC-002",
            "experience_years": 5,
            "rating": 4.7,
            "status": "off_duty",
            "home_hub_id": mother_hub.removeprefix("mother-"),
        },
    )
    assert inactive_driver.status_code == 201
    order_id = reserve_order_id(mysql_client)

    response = mysql_client.post(
        "/api/orders",
        json={
            "order_id": order_id,
            "customer_name": "No Driver Customer",
            "mobile_number": "9876543216",
            "customer_address": "Park Street",
            "priority": "URGENT",
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "No available on-duty driver and idle truck are available."
    )


def test_order_requires_an_idle_truck(mysql_client: TestClient) -> None:
    setup_hubs(mysql_client, available_truck=False)
    order_id = reserve_order_id(mysql_client)

    response = mysql_client.post(
        "/api/orders",
        json={
            "order_id": order_id,
            "customer_name": "No Truck Customer",
            "mobile_number": "9876543221",
            "customer_address": "Park Street",
            "priority": "URGENT",
        },
    )

    assert response.status_code == 409


def test_driver_on_active_trip_is_not_available_for_an_order(
    mysql_client: TestClient,
) -> None:
    _, _, driver_id, _ = setup_hubs(mysql_client)
    sessions = mysql_client.app.state.fleet_store.sessions
    with sessions.begin() as session:
        session.add(
            TripRecord(
                id="TRP-DRIVER-BUSY",
                driver_id=driver_id,
                truck_id="TRK-DRIVER-BUSY",
                source="Mother Hub",
                destination="Customer",
                route_name="Active delivery",
                status="in_progress",
                parcels_total=1,
                parcels_delivered=0,
            )
        )

    order_id = reserve_order_id(mysql_client)
    response = mysql_client.post(
        "/api/orders",
        json={
            "order_id": order_id,
            "customer_name": "Busy Driver Customer",
            "mobile_number": "9876543220",
            "customer_address": "Park Street",
            "priority": "URGENT",
        },
    )

    assert response.status_code == 409


def test_driver_with_an_active_order_is_not_assigned_again(
    mysql_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_hubs(mysql_client)
    monkeypatch.setattr(order_endpoints, "road_routes", fake_road_routes)

    first_order_id = reserve_order_id(mysql_client)
    first_order = mysql_client.post(
        "/api/orders",
        json={
            "order_id": first_order_id,
            "customer_name": "First Customer",
            "mobile_number": "9876543217",
            "customer_address": "Park Street",
            "priority": "URGENT",
        },
    )
    assert first_order.status_code == 201

    second_order_id = reserve_order_id(mysql_client)
    second_order = mysql_client.post(
        "/api/orders",
        json={
            "order_id": second_order_id,
            "customer_name": "Second Customer",
            "mobile_number": "9876543218",
            "customer_address": "Park Street",
            "priority": "URGENT",
        },
    )

    assert second_order.status_code == 409


@pytest.mark.parametrize("priority", ["URGENT", "HIGH", "CRITICAL"])
def test_urgent_orders_use_direct_route_without_subhub(
    mysql_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    priority: str,
) -> None:
    mother_id, _, driver_id, truck_id = setup_hubs(mysql_client)
    monkeypatch.setattr(order_endpoints, "road_routes", fake_road_routes)
    order_id = reserve_order_id(mysql_client)

    response = mysql_client.post(
        "/api/orders",
        json={
            "order_id": order_id,
            "customer_name": "Urgent Customer",
            "mobile_number": "9876543211",
            "customer_address": "Park Street",
            "priority": priority,
        },
    )

    assert response.status_code == 201
    order = response.json()
    assert order["priority"] == priority
    assert order["mother_hub_id"] == mother_id
    assert order["assigned_driver_id"] == driver_id
    assert order["assigned_truck_id"] == truck_id
    assert order["mother_hub_distance_km"] > 0
    assert order["subhub_id"] is None
    assert order["route_type"] == "DIRECT"
    assert order["route_distance_km"] == 10
    assert len(order["route_coordinates"]) == 3
    assert len(order["route_options"]) == 3
    route_response = mysql_client.get(f"/api/orders/{order_id}/route")
    assert route_response.status_code == 200
    assert len(route_response.json()["route_options"]) == 3
    assert sorted(
        option["distance_km"] for option in route_response.json()["route_options"]
    ) == [
        10,
        11,
        12,
    ]


def test_invalid_address_does_not_create_order(
    mysql_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_hubs(mysql_client)
    def not_found(_address: str) -> dict[str, object]:
        raise AddressGeocodingError(
            "Could not locate this address in West Bengal. Include the locality and city."
        )

    monkeypatch.setattr(order_endpoints, "resolve_customer_address", not_found)
    order_id = reserve_order_id(mysql_client)

    response = mysql_client.post(
        "/api/orders",
        json={
            "order_id": order_id,
            "customer_name": "Unknown Customer",
            "mobile_number": "9876543212",
            "customer_address": "Unknown delivery address",
            "priority": "NORMAL",
        },
    )

    assert response.status_code == 422
    assert mysql_client.get("/api/orders").json() == []


def test_geocoder_outage_does_not_create_order(
    mysql_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_hubs(mysql_client)

    def unavailable(_address: str) -> dict[str, object]:
        raise GeocoderUnavailableError("The address lookup service is unavailable.")

    monkeypatch.setattr(order_endpoints, "resolve_customer_address", unavailable)
    response = mysql_client.post(
        "/api/orders",
        json={
            "order_id": reserve_order_id(mysql_client),
            "customer_name": "Geocoder Outage Customer",
            "mobile_number": "9876543224",
            "customer_address": "Unknown delivery address",
            "priority": "URGENT",
        },
    )

    assert response.status_code == 503
    assert mysql_client.get("/api/orders").json() == []


def test_missing_road_route_does_not_create_order(
    mysql_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_hubs(mysql_client)
    monkeypatch.setattr(
        order_endpoints,
        "road_route",
        lambda _source, _destination: (_ for _ in ()).throw(
            RoadRouteUnavailableError("No imported road route.")
        ),
    )
    order_id = reserve_order_id(mysql_client)

    response = mysql_client.post(
        "/api/orders",
        json={
            "order_id": order_id,
            "customer_name": "Missing Route Customer",
            "mobile_number": "9876543213",
            "customer_address": "Park Street",
            "priority": "NORMAL",
        },
    )

    assert response.status_code == 503
    assert mysql_client.get("/api/orders").json() == []


def test_order_id_reservations_are_unique_and_status_is_updated(
    mysql_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_hubs(mysql_client)
    first, second = reserve_order_id(mysql_client), reserve_order_id(mysql_client)
    assert first != second
    monkeypatch.setattr(order_endpoints, "road_routes", fake_road_routes)
    created = mysql_client.post(
        "/api/orders",
        json={
            "order_id": first,
            "customer_name": "Status Customer",
            "mobile_number": "9876543214",
            "customer_address": "Park Street",
            "priority": "HIGH",
        },
    )
    assert created.status_code == 201
    duplicate = mysql_client.post(
        "/api/orders",
        json={
            "order_id": first,
            "customer_name": "Duplicate Customer",
            "mobile_number": "9876543215",
            "customer_address": "Park Street",
            "priority": "HIGH",
        },
    )
    assert duplicate.status_code == 409

    updated = mysql_client.patch(
        f"/api/orders/{first}/status", json={"order_status": "IN_TRANSIT"}
    )
    assert updated.status_code == 200
    assert updated.json()["order_status"] == "IN_TRANSIT"
    assert mysql_client.get(f"/api/orders/{first}").status_code == 200


def test_quote_prices_a_normal_order_without_creating_one(
    mysql_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_hubs(mysql_client, available_driver=False)
    monkeypatch.setattr(order_endpoints, "road_route", fake_road_route)

    response = mysql_client.post(
        "/api/orders/quote",
        json={"customer_address": "Park Street", "priority": "NORMAL"},
    )

    assert response.status_code == 200
    quote = response.json()
    assert quote["route_distance_km"] == 20
    assert quote["delivery_charge"] == 160
    assert quote["priority_fee"] == 0
    assert quote["total_charge"] == 160
    assert quote["subhub_name"] is not None
    # A quote creates nothing and needs no fleet.
    assert mysql_client.get("/api/orders").json() == []


def test_quote_prices_a_priority_order_with_the_fee(
    mysql_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_hubs(mysql_client, available_driver=False)
    monkeypatch.setattr(order_endpoints, "road_routes", fake_road_routes)

    response = mysql_client.post(
        "/api/orders/quote",
        json={"customer_address": "Park Street", "priority": "URGENT"},
    )

    assert response.status_code == 200
    quote = response.json()
    assert quote["route_distance_km"] == 10
    assert quote["delivery_charge"] == 80
    assert quote["priority_fee"] == 24
    assert quote["total_charge"] == 104
    assert quote["subhub_name"] is None


def test_created_orders_store_their_charges(
    mysql_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    mother_id, *_ = setup_hubs(mysql_client)
    # A second driver and truck, so both orders can be assigned.
    driver = mysql_client.post(
        "/api/v1/drivers",
        json={
            "name": "Second Order Driver",
            "phone": "9876543201",
            "licence_number": "TEST-LIC-009",
            "experience_years": 3,
            "rating": 4.5,
            "status": "on_duty",
            "home_hub_id": mother_id.removeprefix("mother-"),
        },
    )
    assert driver.status_code == 201
    truck = mysql_client.post(
        "/api/v1/trucks",
        json={
            "registration_number": "WB-TEST-TRK-009",
            "vehicle_type": "van",
            "Payload": 1000,
            "status": "idle",
            "driver_id": driver.json()["id"],
            "home_hub_id": mother_id.removeprefix("mother-"),
        },
    )
    assert truck.status_code == 201
    monkeypatch.setattr(order_endpoints, "road_route", fake_road_route)
    monkeypatch.setattr(order_endpoints, "road_routes", fake_road_routes)

    normal_id = reserve_order_id(mysql_client)
    normal = mysql_client.post(
        "/api/orders",
        json={
            "order_id": normal_id,
            "customer_name": "Normal Customer",
            "mobile_number": "9876543210",
            "customer_address": "Park Street",
            "priority": "NORMAL",
        },
    )
    assert normal.status_code == 201
    assert normal.json()["delivery_charge"] == 160
    assert normal.json()["priority_fee"] == 0
    assert normal.json()["total_charge"] == 160

    urgent_id = reserve_order_id(mysql_client)
    urgent = mysql_client.post(
        "/api/orders",
        json={
            "order_id": urgent_id,
            "customer_name": "Priority Customer",
            "mobile_number": "9876543211",
            "customer_address": "Park Street",
            "priority": "URGENT",
        },
    )
    assert urgent.status_code == 201
    assert urgent.json()["delivery_charge"] == 80
    assert urgent.json()["priority_fee"] == 24
    assert urgent.json()["total_charge"] == 104

    # The charges survive a reload from the database.
    orders = {o["order_id"]: o for o in mysql_client.get("/api/orders").json()}
    assert orders[normal_id]["total_charge"] == 160
    assert orders[urgent_id]["total_charge"] == 104


def _place_normal_order(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> str:
    setup_hubs(client)
    monkeypatch.setattr(order_endpoints, "road_route", fake_road_route)
    order_id = reserve_order_id(client)
    response = client.post(
        "/api/orders",
        json={
            "order_id": order_id,
            "customer_name": "Test Customer",
            "mobile_number": "9876543210",
            "customer_address": "Park Street",
            "priority": "NORMAL",
        },
    )
    assert response.status_code == 201
    return order_id


def test_directions_return_steps_through_every_stop(
    mysql_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    order_id = _place_normal_order(mysql_client, monkeypatch)
    seen: list[list[tuple[float, float]]] = []

    def fake_directions(points: list[tuple[float, float]]) -> list[dict[str, Any]]:
        seen.append(points)
        return [
            {"instruction": "Start on Mother Road", "distance_m": 900, "road": "Mother Road", "leg": 0},
            {"instruction": "Turn left onto Park Street", "distance_m": 400, "road": "Park Street", "leg": 1},
        ]

    monkeypatch.setattr(order_endpoints, "road_directions", fake_directions)
    response = mysql_client.get(f"/api/orders/{order_id}/directions")

    assert response.status_code == 200
    body = response.json()
    assert body["available"] is True
    assert [s["instruction"] for s in body["steps"]][1] == "Turn left onto Park Street"
    assert len(seen[0]) == 3  # mother hub, sub-hub, customer


def test_directions_degrade_when_the_service_is_down(
    mysql_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    order_id = _place_normal_order(mysql_client, monkeypatch)

    def down(_points: list[tuple[float, float]]) -> list[dict[str, Any]]:
        raise RoadRouteUnavailableError("Turn-by-turn directions are unavailable right now.")

    monkeypatch.setattr(order_endpoints, "road_directions", down)
    response = mysql_client.get(f"/api/orders/{order_id}/directions")
    assert response.status_code == 200
    assert response.json()["available"] is False
    assert response.json()["steps"] == []
    assert mysql_client.get("/api/orders/NOPE/directions").status_code == 404


def test_step_text_reads_like_a_sentence() -> None:
    step = order_routing._step_text
    assert step({"maneuver": {"type": "turn", "modifier": "left"}, "name": "Park Street"}) == "Turn left onto Park Street"
    assert step({"maneuver": {"type": "depart"}, "name": ""}) == "Start"
    assert step({"maneuver": {"type": "arrive"}}) == "Arrive at the stop"
    assert step({"maneuver": {"type": "roundabout", "exit": 2}, "name": "AJC Bose Road"}) == "At the roundabout, take exit 2 onto AJC Bose Road"
