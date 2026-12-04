"""Tests for fake fleet records and dashboard endpoints."""

from fastapi.testclient import TestClient

from tests.fleet_helpers import make_mother_hub


def test_health_reports_demo_data_mode(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["dataset_status"] == "demo"


def test_driver_roster_returns_fake_records(client: TestClient) -> None:
    response = client.get("/api/v1/drivers")
    assert response.status_code == 200
    drivers = response.json()
    assert len(drivers) == 22
    assert all(driver["name"] != "Demo Driver" for driver in drivers)
    assert all(len(driver["phone"]) == 10 for driver in drivers)


def test_truck_list_returns_fleet(client: TestClient) -> None:
    response = client.get("/api/v1/trucks")
    assert response.status_code == 200
    assert len(response.json()) == 22
    assert response.json()[0]["Payload"] == 2000
    assert "capacity_kg" not in response.json()[0]


def test_trip_list_labels_estimates_as_mock(client: TestClient) -> None:
    response = client.get("/api/v1/trips")
    assert response.status_code == 200
    trips = response.json()
    assert len(trips) == 7
    assert all(trip["is_mock_estimate"] for trip in trips)


def test_west_bengal_facility_hierarchy_returns_demo_records(client: TestClient) -> None:
    response = client.get("/api/v1/facilities")
    assert response.status_code == 200
    facilities = response.json()
    assert len(facilities) == 18
    assert {facility["tier"] for facility in facilities} == {1, 3}
    assert len([facility for facility in facilities if facility["tier"] == 1]) == 5
    assert len([facility for facility in facilities if facility["tier"] == 3]) == 13
    assert all(facility["pincode"].isdigit() for facility in facilities)


def test_create_facility_persists_to_sql_store(mysql_client: TestClient) -> None:
    payload = {
        "name": "Siliguri Delivery Station",
        "code": "WB-SLG-01",
        "facility_type": "Delivery Station",
        "tier": 3,
        "district": "Darjeeling",
        "city": "Siliguri",
        "address": "Siliguri service zone",
        "pincode": "734001",
        "latitude": 26.7271,
        "longitude": 88.3953,
    }
    response = mysql_client.post("/api/v1/facilities", json=payload)
    assert response.status_code == 201
    created = response.json()
    assert created["id"]
    assert created["status"] == "active"


def test_admin_high_priority_delivery_is_created_in_demo_mode(client: TestClient) -> None:
    response = client.post(
        "/api/v1/trips/deliveries",
        json={
            "source": "Panchla",
            "destination": "New Town",
            "parcels_total": 3,
            "priority": "high",
        },
    )
    assert response.status_code == 201
    delivery = response.json()
    assert delivery["priority"] == "high"
    assert delivery["routing_mode"] == "direct"
    assert delivery["origin_facility_id"] == "FAC-WB-001"
    assert delivery["destination_facility_id"] == "FAC-WB-101"
    assert "Direct:" in delivery["route_name"]


def test_package_journey_and_tier_route_plan(client: TestClient) -> None:
    events = client.get("/api/v1/journeys", params={"trip_id": "TRP-001"})
    assert events.status_code == 200
    assert events.json()
    assert [event["tier"] for event in events.json()] == [1, 2, 3]

    plan = client.post(
        "/routes/tier-plan",
        json={
            "origin_facility_id": "FAC-WB-001",
            "destination_facility_id": "FAC-WB-101",
            "destination_tier": 3,
            "preference": "balanced",
        },
    )
    assert plan.status_code == 200
    tiers = [step["tier"] for step in plan.json()["steps"]]
    assert tiers == [1, 3]


def test_dashboard_summary_matches_demo_records(client: TestClient) -> None:
    response = client.get("/api/v1/dashboard/summary")
    assert response.status_code == 200
    assert response.json() == {
        "drivers_total": 22,
        "drivers_on_duty": 19,
        "trucks_total": 22,
        "trucks_in_garage": 2,
        "trucks_on_road": 5,
        "trips_in_progress": 5,
        "trips_completed": 2,
    }


def test_demo_mode_rejects_writes(client: TestClient) -> None:
    response = client.post(
        "/api/v1/drivers",
        json={
            "name": "Sample Driver",
            "phone": "1234567890",
            "licence_number": "FAKE-LIC-100",
            "experience_years": 2,
        },
    )
    assert response.status_code == 503


def test_create_driver_persists_to_sql_store(mysql_client: TestClient) -> None:
    payload = {
        "name": "Sample Driver",
        "phone": "1234567890",
        "licence_number": "FAKE-LIC-100",
        "experience_years": 2,
        "rating": 4.5,
        "home_hub_id": make_mother_hub(mysql_client),
    }

    response = mysql_client.post("/api/v1/drivers", json=payload)

    assert response.status_code == 201
    created = response.json()
    assert created["id"]
    assert created["phone"] == payload["phone"]
    assert any(
        driver["id"] == created["id"]
        for driver in mysql_client.get("/api/v1/drivers").json()
    )


def test_create_truck_persists_to_sql_store(mysql_client: TestClient) -> None:
    payload = {
        "registration_number": "DEMO-NEW-001",
        "vehicle_type": "truck",
        "Payload": 5000,
        "home_hub_id": make_mother_hub(mysql_client),
    }

    response = mysql_client.post("/api/v1/trucks", json=payload)

    assert response.status_code == 201
    created = response.json()
    assert created["id"]
    assert created["Payload"] == 5000
    assert created["status"] == "garage"
    assert any(
        truck["id"] == created["id"]
        for truck in mysql_client.get("/api/v1/trucks").json()
    )


def test_create_trip_persists_to_sql_store(mysql_client: TestClient) -> None:
    payload = {
        "driver_id": "driver-demo-001",
        "truck_id": "truck-demo-001",
        "source": "Origin",
        "destination": "Destination",
        "route_name": "Sample Route",
        "parcels_total": 5,
    }

    response = mysql_client.post("/api/v1/trips", json=payload)

    assert response.status_code == 201
    created = response.json()
    assert created["id"]
    assert created["parcels_delivered"] == 0
    assert created["is_mock_estimate"] is True
    assert any(
        trip["id"] == created["id"]
        for trip in mysql_client.get("/api/v1/trips").json()
    )


def test_create_driver_validates_phone_number(mysql_client: TestClient) -> None:
    response = mysql_client.post(
        "/api/v1/drivers",
        json={
            "name": "Sample Driver",
            "phone": "12345",
            "licence_number": "FAKE-LIC-100",
            "experience_years": 2,
        },
    )

    assert response.status_code == 422


def test_create_trip_rejects_delivered_count_above_total(
    mysql_client: TestClient,
) -> None:
    response = mysql_client.post(
        "/api/v1/trips",
        json={
            "driver_id": "driver-demo-001",
            "truck_id": "truck-demo-001",
            "source": "Origin",
            "destination": "Destination",
            "route_name": "Sample Route",
            "parcels_total": 2,
            "parcels_delivered": 3,
        },
    )

    assert response.status_code == 422
