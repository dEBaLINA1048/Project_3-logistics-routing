"""Shared helper for tests that add drivers and trucks through the API."""

from fastapi.testclient import TestClient

from app.db.postgres import sync_hubs_from_facilities


def make_mother_hub(client: TestClient, name: str = "Test Mother Hub", lat: float = 22.5, lon: float = 88.3) -> str:
    """Add a Mother Hub facility, sync the hub tables, and return the facility id (a valid home_hub_id)."""
    response = client.post(
        "/api/v1/facilities",
        json={
            "name": name, "code": name[:12], "facility_type": "Mother Hub", "tier": 1,
            "district": "Kolkata", "city": name, "address": f"{name} address", "pincode": "700001",
            "latitude": lat, "longitude": lon,
        },
    )
    assert response.status_code == 201
    sync_hubs_from_facilities(client.app.state.fleet_store.sessions)
    return response.json()["id"]
