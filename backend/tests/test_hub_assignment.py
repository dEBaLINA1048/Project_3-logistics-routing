"""Mother Hub / Sub-Hub hierarchy and address fallback for hub assignment."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.v1.endpoints import orders as order_endpoints
from app.db.models import FacilityRecord, MotherHubRecord, SubHubRecord
from app.db.postgres import sync_hubs_from_facilities
from app.services import geocoding
from app.services.geocoding import AddressGeocodingError
from app.services.pincodes import extract_pincode, pincode_point
from tests.test_orders_api import fake_road_route, reserve_order_id

FACILITIES = Path(__file__).resolve().parents[1] / "data" / "demo" / "facilities.json"

EXPECTED_HIERARCHY = {
    "Dankuni Mother Hub": {
        "Shibpur / Howrah Sub-Hub": "711102",
        "Tollygunge / South Kolkata Sub-Hub": "700040",
        "Bally / Belur Sub-Hub": "711205",
    },
    "Haringhata Mega Mother Hub": {
        "Madhyamgram Sub-Hub": "700129",
        "Salt Lake Sector V Sub-Hub": "700091",
        "Kalyani Sub-Hub": "741235",
    },
    "Uluberia Mother Hub": {
        "Kharagpur Sub-Hub": "721301",
        "Haldia Sub-Hub": "721657",
        "Tamluk Sub-Hub": "721636",
    },
    "Durgapur\u2013Asansol Regional Hub": {
        "Bardhaman Town Sub-Hub": "713103",
        "Bankura Sub-Hub": "722173",
    },
    "Siliguri North Bengal Hub": {
        "Malda Sub-Hub": "732142",
        "Jalpaiguri Sub-Hub": "735101",
    },
}

ADDRESS = "Joteghanashyam, Paschim medinipur, 721153"


def load_demo_hubs(client: TestClient) -> None:
    sessions = client.app.state.fleet_store.sessions
    with sessions.begin() as session:
        for record in json.loads(FACILITIES.read_text(encoding="utf-8")):
            session.add(FacilityRecord(**record))
    sync_hubs_from_facilities(sessions)


def add_driver_and_truck(client: TestClient, hub: str = "FAC-WB-003") -> None:
    driver = client.post(
        "/api/v1/drivers",
        json={
            "name": "Hub Test Driver",
            "phone": "9876543201",
            "licence_number": "TEST-LIC-HUB",
            "experience_years": 5,
            "rating": 4.5,
            "status": "on_duty",
            "home_hub_id": hub,
        },
    )
    assert driver.status_code == 201
    truck = client.post(
        "/api/v1/trucks",
        json={
            "registration_number": "WB-HUB-TRK-001",
            "vehicle_type": "van",
            "Payload": 1200,
            "status": "idle",
            "driver_id": driver.json()["id"],
            "home_hub_id": hub,
        },
    )
    assert truck.status_code == 201


def test_hubs_match_the_mother_hub_sub_hub_structure(mysql_client: TestClient) -> None:
    load_demo_hubs(mysql_client)
    sessions = mysql_client.app.state.fleet_store.sessions
    with sessions() as session:
        mothers = {hub.id: hub for hub in session.query(MotherHubRecord)}
        actual: dict[str, dict[str, str]] = {hub.name: {} for hub in mothers.values()}
        facility_pincode = {
            facility.id: facility.pincode for facility in session.query(FacilityRecord)
        }
        for sub in session.query(SubHubRecord):
            actual[mothers[sub.parent_mother_hub_id].name][sub.name] = facility_pincode[
                sub.source_facility_id
            ]
    assert actual == EXPECTED_HIERARCHY


def unresolvable(monkeypatch: pytest.MonkeyPatch) -> None:
    def miss(_address: str) -> dict[str, object]:
        raise AddressGeocodingError("not found")

    monkeypatch.setattr(geocoding, "geocode_address", miss)
    monkeypatch.setattr(geocoding, "search_openstreetmap_places", lambda *_a, **_k: [])


def test_unknown_village_falls_back_to_its_pincode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unresolvable(monkeypatch)
    result = geocoding.resolve_customer_address(ADDRESS)
    assert result["location_method"] == "pincode"
    assert (result["latitude"], result["longitude"]) == pincode_point("721153")
    assert extract_pincode(ADDRESS) == "721153"


def test_address_without_pincode_is_still_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unresolvable(monkeypatch)
    with pytest.raises(AddressGeocodingError):
        geocoding.resolve_customer_address("Joteghanashyam, Paschim medinipur")


def test_state_level_geocoder_results_are_ignored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Response:
        def raise_for_status(self) -> None:
            pass

        def json(self) -> list[dict[str, object]]:
            return [
                {
                    "lat": "22.9965",
                    "lon": "87.6856",
                    "display_name": "West Bengal, India",
                    "addresstype": "state",
                    "address": {"state": "West Bengal", "country_code": "in"},
                }
            ]

    monkeypatch.setattr(geocoding.httpx, "get", lambda *_a, **_k: Response())
    with pytest.raises(AddressGeocodingError):
        geocoding.geocode_address(ADDRESS)


def test_photon_state_centroid_is_not_a_suggestion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Response:
        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict[str, object]:
            return {
                "features": [
                    {
                        "properties": {
                            "name": "West Bengal",
                            "state": "West Bengal",
                            "countrycode": "IN",
                            "osm_value": "state",
                        },
                        "geometry": {"coordinates": [87.6856, 22.9965]},
                    }
                ]
            }

    monkeypatch.setattr(geocoding.httpx, "get", lambda *_a, **_k: Response())
    assert geocoding.search_openstreetmap_places("West Bengal") == []


@pytest.mark.parametrize("priority, expected_subhub", [("NORMAL", True), ("URGENT", False)])
def test_721153_is_served_from_uluberia(
    mysql_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    priority: str,
    expected_subhub: bool,
) -> None:
    load_demo_hubs(mysql_client)
    add_driver_and_truck(mysql_client)
    unresolvable(monkeypatch)
    monkeypatch.setattr(order_endpoints, "road_route", fake_road_route)
    monkeypatch.setattr(
        order_endpoints,
        "road_routes",
        lambda source, destination: [
            {
                **fake_road_route(source, destination),
                "source": "OSRM",
            }
        ],
    )
    response = mysql_client.post(
        "/api/orders",
        json={
            "order_id": reserve_order_id(mysql_client),
            "customer_name": "Test Customer",
            "mobile_number": "9876543210",
            "customer_address": ADDRESS,
            "priority": priority,
        },
    )
    assert response.status_code == 201, response.text
    order = response.json()
    assert order["mother_hub_name"] == "Uluberia Mother Hub"
    if expected_subhub:
        assert order["subhub_name"] in EXPECTED_HIERARCHY["Uluberia Mother Hub"]
    else:
        assert order["subhub_id"] is None


def fake_photon(monkeypatch: pytest.MonkeyPatch, features: list[dict[str, object]]):
    calls: list[dict[str, object]] = []

    class Response:
        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict[str, object]:
            return {"features": features}

    def get(_url: str, **kwargs: object) -> Response:
        calls.append(kwargs["params"])  # type: ignore[arg-type]
        return Response()

    monkeypatch.setattr(geocoding.httpx, "get", get)
    return calls


def landmark_feature(name: str, lat: float, lon: float, **extra: str) -> dict[str, object]:
    return {
        "properties": {"name": name, "state": "West Bengal", "countrycode": "IN", **extra},
        "geometry": {"coordinates": [lon, lat]},
    }


def test_landmark_near_the_pincode_area_refines_the_point(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unresolvable(monkeypatch)
    calls = fake_photon(monkeypatch, [landmark_feature("Jotghanashyam High School", 22.70, 87.70)])
    result = geocoding.resolve_customer_address(ADDRESS, landmark="High School")
    assert result["location_method"] == "landmark"
    assert (result["latitude"], result["longitude"]) == (22.70, 87.70)
    assert "Jotghanashyam High School" in result["full_address"]
    centre = pincode_point("721153")
    assert (calls[0]["lat"], calls[0]["lon"]) == centre  # pincode area first, then landmark


def test_far_away_or_coarse_landmark_matches_fall_back_to_pincode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unresolvable(monkeypatch)
    fake_photon(
        monkeypatch,
        [
            landmark_feature("High School", 26.7, 88.4),  # another district
            landmark_feature("West Bengal", 22.66, 87.74, osm_value="state"),
        ],
    )
    result = geocoding.resolve_customer_address(ADDRESS, landmark="High School")
    assert result["location_method"] == "pincode"
    assert (result["latitude"], result["longitude"]) == pincode_point("721153")


def test_landmark_without_pincode_does_not_hide_the_not_found_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unresolvable(monkeypatch)
    with pytest.raises(AddressGeocodingError):
        geocoding.resolve_customer_address("Joteghanashyam", landmark="High School")


def test_order_accepts_landmark_and_blank_landmark(
    mysql_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    load_demo_hubs(mysql_client)
    add_driver_and_truck(mysql_client)
    seen: list[str | None] = []

    def resolve(address: str, landmark: str | None = None) -> dict[str, object]:
        seen.append(landmark)
        return {"full_address": address, "latitude": 22.66, "longitude": 87.74}

    monkeypatch.setattr(order_endpoints, "resolve_customer_address", resolve)
    monkeypatch.setattr(order_endpoints, "road_route", fake_road_route)
    monkeypatch.setattr(
        order_endpoints, "road_routes",
        lambda s, d: [{**fake_road_route(s, d), "source": "OSRM"}],
    )
    response = mysql_client.post(
        "/api/orders",
        json={
            "order_id": reserve_order_id(mysql_client),
            "customer_name": "Test Customer",
            "mobile_number": "9876543210",
            "customer_address": ADDRESS,
            "landmark": "  Kali temple ",
            "priority": "URGENT",
        },
    )
    assert response.status_code == 201, response.text
    assert seen == ["Kali temple"]


def add_driver(
    client: TestClient, name: str, rating: float, route: str | None, n: int,
    hub: str = "FAC-WB-001",
) -> str:
    driver = client.post(
        "/api/v1/drivers",
        json={
            "name": name,
            "phone": f"98765432{n:02d}",
            "licence_number": f"TEST-LIC-R{n}",
            "experience_years": 5,
            "rating": rating,
            "status": "on_duty",
            "home_hub_id": hub,
            **({"route_name": route} if route else {}),
        },
    )
    assert driver.status_code == 201, driver.text
    driver_id = driver.json()["id"]
    truck = client.post(
        "/api/v1/trucks",
        json={
            "registration_number": f"WB-RT-TRK-{n:03d}",
            "vehicle_type": "van",
            "Payload": 1200,
            "status": "idle",
            "driver_id": driver_id,
            "home_hub_id": hub,
        },
    )
    assert truck.status_code == 201, truck.text
    return driver_id


def order_near(client: TestClient, monkeypatch: pytest.MonkeyPatch, lat: float, lon: float) -> dict:
    monkeypatch.setattr(
        order_endpoints,
        "resolve_customer_address",
        lambda address, landmark=None: {"full_address": address, "latitude": lat, "longitude": lon},
    )
    monkeypatch.setattr(order_endpoints, "road_route", fake_road_route)
    monkeypatch.setattr(
        order_endpoints, "road_routes",
        lambda s, d: [{**fake_road_route(s, d), "source": "OSRM"}],
    )
    response = client.post(
        "/api/orders",
        json={
            "order_id": reserve_order_id(client),
            "customer_name": "Test Customer",
            "mobile_number": "9876543210",
            "customer_address": "Somewhere",
            "priority": "URGENT",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_driver_on_the_orders_hub_route_is_preferred(
    mysql_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    load_demo_hubs(mysql_client)
    top_rated_elsewhere = add_driver(mysql_client, "Kalyani Driver", 4.9, "Kalyani Regional Route", 1)
    local = add_driver(mysql_client, "Dankuni Driver", 4.0, "Dankuni-Howrah Delivery Route", 2)
    order = order_near(mysql_client, monkeypatch, 22.68, 88.30)  # next to Dankuni Mother Hub
    assert order["mother_hub_name"] == "Dankuni Mother Hub"
    assert order["assigned_driver_id"] == local != top_rated_elsewhere


def test_best_rated_driver_is_used_when_nobody_matches_the_hub(
    mysql_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    load_demo_hubs(mysql_client)
    best = add_driver(mysql_client, "Best Driver", 4.9, "Kalyani Regional Route", 1)
    add_driver(mysql_client, "Other Driver", 4.0, None, 2)
    order = order_near(mysql_client, monkeypatch, 22.68, 88.30)
    assert order["assigned_driver_id"] == best


# ---- hub fleets -------------------------------------------------------------------

MOTHER_FACILITIES = {
    "FAC-WB-001": "Dankuni Mother Hub",
    "FAC-WB-002": "Haringhata Mega Mother Hub",
    "FAC-WB-003": "Uluberia Mother Hub",
    "FAC-WB-004": "Durgapur\u2013Asansol Regional Hub",
    "FAC-WB-005": "Siliguri North Bengal Hub",
}
DATA = FACILITIES.parent


def read(collection: str) -> list[dict]:
    return json.loads((DATA / f"{collection}.json").read_text(encoding="utf-8"))


def test_every_mother_hub_has_four_or_five_trucks_each_with_its_own_driver() -> None:
    drivers = {d["id"]: d for d in read("drivers")}
    trucks = {t["id"]: t for t in read("trucks")}
    assert {d["home_hub_id"] for d in drivers.values()} == set(MOTHER_FACILITIES)
    for hub in MOTHER_FACILITIES:
        hub_trucks = [t for t in trucks.values() if t["home_hub_id"] == hub]
        hub_drivers = [d for d in drivers.values() if d["home_hub_id"] == hub]
        assert 4 <= len(hub_trucks) <= 5, hub
        assert len(hub_drivers) == len(hub_trucks), hub
    for truck in trucks.values():
        driver = drivers[truck["driver_id"]]
        assert driver["truck_id"] == truck["id"]
        assert driver["home_hub_id"] == truck["home_hub_id"]


def test_driver_seed_data_looks_real() -> None:
    drivers = read("drivers")
    assert not any("demo" in d["name"].lower() for d in drivers)
    phones = [d["phone"] for d in drivers]
    assert len(set(phones)) == len(phones)
    assert all(len(p) == 10 and p[0] in "6789" and not p.startswith("9000000") for p in phones)
    assert len({d["licence_number"] for d in drivers}) == len(drivers)
    assert len({d["rating"] for d in drivers}) > 8
    assert min(d["experience_years"] for d in drivers) <= 2
    assert max(d["experience_years"] for d in drivers) >= 12


def seeded_client(client: TestClient) -> TestClient:
    load_demo_hubs(client)
    sessions = client.app.state.fleet_store.sessions
    from app.db.postgres import seed_hub_fleet

    assert seed_hub_fleet(sessions)["drivers"] == 22
    return client


def place_near_uluberia(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        order_endpoints,
        "resolve_customer_address",
        lambda address, landmark=None: {"full_address": address, "latitude": 22.45, "longitude": 88.10},
    )
    monkeypatch.setattr(order_endpoints, "road_route", fake_road_route)
    monkeypatch.setattr(
        order_endpoints, "road_routes",
        lambda s, d: [{**fake_road_route(s, d), "source": "OSRM"}],
    )
    return client.post(
        "/api/orders",
        json={
            "order_id": reserve_order_id(client),
            "customer_name": "Test Customer",
            "mobile_number": "9876543210",
            "customer_address": "Near Uluberia",
            "priority": "URGENT",
        },
    )


def test_order_uses_only_the_assigned_hubs_own_fleet(
    mysql_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded_client(mysql_client)
    response = place_near_uluberia(mysql_client, monkeypatch)
    assert response.status_code == 201, response.text
    order = response.json()
    assert order["mother_hub_name"] == "Uluberia Mother Hub"
    drivers = {d["id"]: d for d in mysql_client.get("/api/v1/drivers").json()}
    trucks = {t["id"]: t for t in mysql_client.get("/api/v1/trucks").json()}
    assert drivers[order["assigned_driver_id"]]["home_hub_id"] == "FAC-WB-003"
    assert trucks[order["assigned_truck_id"]]["home_hub_id"] == "FAC-WB-003"
    # Durgapur's DRV-004 (4.9) is rated higher but belongs to another hub.
    assert order["assigned_driver_id"] == "DRV-017"


def test_hub_fleet_runs_out_instead_of_borrowing_from_another_hub(
    mysql_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded_client(mysql_client)
    served = []
    for _ in range(4):  # Uluberia has four trucks
        response = place_near_uluberia(mysql_client, monkeypatch)
        assert response.status_code == 201, response.text
        served.append(response.json()["assigned_truck_id"])
    assert len(set(served)) == 4  # a truck already on an order is never given a second one

    fifth = place_near_uluberia(mysql_client, monkeypatch)
    assert fifth.status_code == 409
    assert "No truck is available at Uluberia Mother Hub" in fifth.json()["detail"]
    assert len(mysql_client.get("/api/orders").json()) == 4  # nothing was created


def test_hub_with_all_trucks_in_the_garage_has_no_truck_available(
    mysql_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded_client(mysql_client)
    from app.db.models import TruckRecord

    sessions = mysql_client.app.state.fleet_store.sessions
    with sessions.begin() as session:
        for truck in session.query(TruckRecord).filter_by(home_hub_id="FAC-WB-003"):
            truck.status = "garage"
    response = place_near_uluberia(mysql_client, monkeypatch)
    assert response.status_code == 409
    assert "No truck is available at Uluberia Mother Hub" in response.json()["detail"]


def test_seed_hub_fleet_fills_gaps_without_overwriting(mysql_client: TestClient) -> None:
    from app.db.models import DriverRecord
    from app.db.postgres import seed_hub_fleet

    sessions = mysql_client.app.state.fleet_store.sessions
    with sessions.begin() as session:  # an older database row: renamed by hand, no home hub yet
        session.add(DriverRecord(
            id="DRV-001", name="Edited Name", phone="9831204518", licence_number="X",
            experience_years=9, rating=4.8, status="on_duty",
        ))
    counts = seed_hub_fleet(sessions)
    assert counts == {"drivers": 21, "trucks": 22, "home_hub": 1}
    with sessions() as session:
        row = session.get(DriverRecord, "DRV-001")
        assert (row.name, row.home_hub_id) == ("Edited Name", "FAC-WB-001")
    assert seed_hub_fleet(sessions) == {"drivers": 0, "trucks": 0, "home_hub": 0}


def test_seed_hub_fleet_waits_for_the_old_placeholder_rows_to_be_renamed(
    mysql_client: TestClient,
) -> None:
    from app.db.models import DriverRecord
    from app.db.postgres import seed_hub_fleet

    sessions = mysql_client.app.state.fleet_store.sessions
    with sessions.begin() as session:
        session.add(DriverRecord(
            id="driver-demo-001", name="Old", phone="9000000101", licence_number="X",
            experience_years=1, rating=4.0, status="on_duty",
        ))
    assert seed_hub_fleet(sessions) == {"drivers": 0, "trucks": 0, "home_hub": 0}
