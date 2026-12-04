"""Address suggestions, free-form order addresses, and delivery/tier-plan behavior."""

import httpx
import pytest
from fastapi.testclient import TestClient

from tests.fleet_helpers import make_mother_hub

from app.api.v1.endpoints import addresses as address_endpoints
from app.api.v1.endpoints import orders as order_endpoints
from app.services import geocoding
from app.services.address_catalog import (
    AddressNotFoundError,
    resolve_address,
    search_addresses,
)
from app.services.geocoding import (
    AddressGeocodingError,
    GeocoderUnavailableError,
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


def test_geocoder_uses_typed_address_and_returns_a_west_bengal_location(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, dict[str, object], dict[str, str]]] = []

    def fake_get(url: str, **kwargs: object) -> httpx.Response:
        calls.append((url, kwargs["params"], kwargs["headers"]))
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json=[
                {
                    "lat": "22.5904",
                    "lon": "88.3049",
                    "display_name": "Mohishgot, Howrah, West Bengal, India",
                    "address": {"state": "West Bengal", "country_code": "in"},
                }
            ],
        )

    monkeypatch.setenv("GEOCODER_URL", "https://geocoder.example/search")
    monkeypatch.setenv("GEOCODER_USER_AGENT", "PrithibiRoute-test")
    monkeypatch.setattr(geocoding.httpx, "get", fake_get)

    result = geocoding.geocode_address("Mohishgot, Kolkata")

    assert result == {
        "full_address": "Mohishgot, Howrah, West Bengal, India",
        "latitude": 22.5904,
        "longitude": 88.3049,
    }
    assert calls == [
        (
            "https://geocoder.example/search",
            {
                "q": "Mohishgot, Kolkata",
                "format": "jsonv2",
                "addressdetails": 1,
                "limit": 5,
                "countrycodes": "in",
            },
            {"User-Agent": "PrithibiRoute-test"},
        )
    ]


def test_openstreetmap_typeahead_is_bounded_and_west_bengal_filtered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, dict[str, object]]] = []

    def fake_get(url: str, **kwargs: object) -> httpx.Response:
        calls.append((url, kwargs["params"]))
        return httpx.Response(
            200,
            request=httpx.Request("GET", url),
            json={
                "features": [
                    {
                        "properties": {
                            "name": "Jote Para",
                            "district": "Matigara",
                            "state": "West Bengal",
                            "country": "India",
                            "countrycode": "IN",
                        },
                        "geometry": {"coordinates": [88.375, 26.709]},
                    },
                    {
                        "properties": {
                            "name": "Jota",
                            "state": "Jharkhand",
                            "country": "India",
                            "countrycode": "IN",
                        },
                        "geometry": {"coordinates": [86.062, 22.717]},
                    },
                    {
                        "properties": {
                            "name": "Outside West Bengal",
                            "state": "West Bengal",
                            "country": "India",
                            "countrycode": "IN",
                        },
                        "geometry": {"coordinates": [90.0, 22.5]},
                    },
                    {
                        "properties": {
                            "name": "Unrelated University",
                            "city": "Kolkata",
                            "state": "West Bengal",
                            "country": "India",
                            "countrycode": "IN",
                        },
                        "geometry": {"coordinates": [88.4, 22.5]},
                    },
                    {
                        "properties": {
                            "name": "West Bengal",
                            "type": "state",
                            "state": "West Bengal",
                            "country": "India",
                            "countrycode": "IN",
                        },
                        "geometry": {"coordinates": [87.6, 22.9]},
                    },
                ]
            },
        )

    monkeypatch.setattr(geocoding.httpx, "get", fake_get)

    result = geocoding.search_openstreetmap_places("Jote", limit=4)

    assert result == [
        {
            "id": None,
            "name": "Jote Para",
            "full_address": "Jote Para, Matigara, West Bengal, India",
            "source": "openstreetmap",
            "locality": "",
            "city": "",
            "district": "Matigara",
            "pincode": "",
            "latitude": 26.709,
            "longitude": 88.375,
        }
    ]
    # The typed text goes first (biased towards Kolkata); the state-suffix retry is not needed.
    assert calls == [
        (
            geocoding.PHOTON_SEARCH_URL,
            {
                "q": "Jote",
                "lat": geocoding.KOLKATA_BIAS[0],
                "lon": geocoding.KOLKATA_BIAS[1],
                "location_bias_scale": 0.7,
                "bbox": "85.5,21.5,89.9,27.5",
                "countrycode": "IN",
                "limit": 10,
                "lang": "en",
            },
        )
    ]


def test_typeahead_retries_with_state_suffix_and_prefix_matches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A sparse fragment ("mohis") matches nothing usable raw, so it is retried
    with the state suffix; the still-typed last word only needs to start a word."""
    calls: list[str] = []

    def fake_get(url: str, **kwargs: object) -> httpx.Response:
        params = kwargs["params"]
        calls.append(str(params["q"]))
        features = (
            [
                {
                    "properties": {
                        "name": "Mohishgote SubCentre",
                        "district": "Howrah",
                        "state": "West Bengal",
                        "country": "India",
                        "countrycode": "IN",
                    },
                    "geometry": {"coordinates": [88.1, 22.5]},
                },
                {
                    "properties": {
                        "name": "Mohanpur",
                        "district": "Howrah",
                        "state": "West Bengal",
                        "country": "India",
                        "countrycode": "IN",
                    },
                    "geometry": {"coordinates": [88.2, 22.6]},
                },
            ]
            if str(params["q"]).endswith("West Bengal, India")
            else [
                {
                    "properties": {
                        "name": "Mohishkhola",
                        "state": "Khulna",
                        "country": "Bangladesh",
                        "countrycode": "BD",
                    },
                    "geometry": {"coordinates": [89.5, 22.9]},
                }
            ]
        )
        return httpx.Response(
            200,
            request=httpx.Request("GET", url),
            json={"features": features},
        )

    monkeypatch.setattr(geocoding.httpx, "get", fake_get)

    result = geocoding.search_openstreetmap_places("mohis")

    # "Mohishgote" starts with the typed "mohis"; "Mohanpur" does not.
    assert [s["name"] for s in result] == ["Mohishgote SubCentre"]
    assert calls == ["mohis", "mohis, West Bengal, India"]


def test_typeahead_caches_recent_results(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def fake_get(url: str, **kwargs: object) -> httpx.Response:
        calls.append(str(kwargs["params"]["q"]))
        return httpx.Response(
            200,
            request=httpx.Request("GET", url),
            json={"features": []},
        )

    monkeypatch.setattr(geocoding.httpx, "get", fake_get)

    assert geocoding.search_openstreetmap_places("zzzz-nothing") == []
    assert geocoding.search_openstreetmap_places("zzzz-nothing") == []
    # Raw query and one suffix retry; the repeat is served from the cache.
    assert calls == ["zzzz-nothing", "zzzz-nothing, West Bengal, India"]


def test_reverse_lookup_returns_the_nearest_named_place(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_get(url: str, **kwargs: object) -> httpx.Response:
        return httpx.Response(
            200,
            request=httpx.Request("GET", url),
            json={
                "features": [
                    {
                        "properties": {
                            "state": "West Bengal",
                            "countrycode": "IN",
                        },
                        "geometry": {"coordinates": [88.364, 22.573]},
                    },
                    {
                        "properties": {
                            "street": "Park Street",
                            "locality": "Park Street area",
                            "city": "Kolkata",
                            "district": "Kolkata",
                            "state": "West Bengal",
                            "country": "India",
                            "countrycode": "IN",
                            "postcode": "700016",
                        },
                        "geometry": {"coordinates": [88.364, 22.573]},
                    },
                ]
            },
        )

    monkeypatch.setattr(geocoding.httpx, "get", fake_get)

    result = geocoding.reverse_openstreetmap(22.5726, 88.3639)

    assert result == {
        "id": None,
        "name": "Park Street",
        "full_address": "Park Street, Park Street area, Kolkata, West Bengal, 700016, India",
        "source": "map_pin",
        "locality": "Park Street area",
        "city": "Kolkata",
        "district": "Kolkata",
        "pincode": "700016",
        "latitude": 22.5726,
        "longitude": 88.3639,
    }


def test_reverse_lookup_rejects_points_outside_west_bengal() -> None:
    with pytest.raises(AddressGeocodingError, match="West Bengal"):
        geocoding.reverse_openstreetmap(28.6139, 77.209)


def test_reverse_lookup_without_a_named_place_is_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_get(url: str, **kwargs: object) -> httpx.Response:
        return httpx.Response(
            200,
            request=httpx.Request("GET", url),
            json={"features": []},
        )

    monkeypatch.setattr(geocoding.httpx, "get", fake_get)

    with pytest.raises(AddressGeocodingError, match="does not know this spot"):
        geocoding.reverse_openstreetmap(23.1234, 87.9876)


def test_reverse_endpoint_fills_address_from_map_point(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        address_endpoints,
        "reverse_openstreetmap",
        lambda lat, lon: {
            "id": None,
            "source": "map_pin",
            "name": "Park Street",
            "full_address": "Park Street, Kolkata, West Bengal 700016",
            "locality": "Park Street area",
            "city": "Kolkata",
            "district": "Kolkata",
            "pincode": "700016",
            "latitude": lat,
            "longitude": lon,
        },
    )

    response = client.get("/api/addresses/reverse", params={"lat": 22.5726, "lon": 88.3639})

    assert response.status_code == 200
    body = response.json()
    assert body["source"] == "map_pin"
    assert body["full_address"] == "Park Street, Kolkata, West Bengal 700016"
    assert (body["latitude"], body["longitude"]) == (22.5726, 88.3639)


def test_reverse_endpoint_reports_out_of_area_and_outage(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        address_endpoints,
        "reverse_openstreetmap",
        lambda lat, lon: (_ for _ in ()).throw(
            AddressGeocodingError("The pinned location must be inside West Bengal.")
        ),
    )
    response = client.get("/api/addresses/reverse", params={"lat": 28.6, "lon": 77.2})
    assert response.status_code == 400
    assert "West Bengal" in response.json()["detail"]

    monkeypatch.setattr(
        address_endpoints,
        "reverse_openstreetmap",
        lambda lat, lon: (_ for _ in ()).throw(
            GeocoderUnavailableError("OpenStreetMap address lookup is unavailable.")
        ),
    )
    response = client.get("/api/addresses/reverse", params={"lat": 22.57, "lon": 88.36})
    assert response.status_code == 503


def test_geocoder_rejects_locations_outside_west_bengal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_get(url: str, **_kwargs: object) -> httpx.Response:
        return httpx.Response(
            200,
            request=httpx.Request("GET", url),
            json=[
                {
                    "lat": "28.6139",
                    "lon": "77.2090",
                    "display_name": "New Delhi, India",
                    "address": {"state": "Delhi", "country_code": "in"},
                }
            ],
        )

    monkeypatch.setattr(geocoding.httpx, "get", fake_get)

    with pytest.raises(AddressGeocodingError, match="West Bengal"):
        geocoding.geocode_address("Some address")


def test_geocoder_service_failure_is_reported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def failed_get(url: str, **_kwargs: object) -> httpx.Response:
        request = httpx.Request("GET", url)
        raise httpx.ConnectError("unavailable", request=request)

    monkeypatch.setattr(geocoding.httpx, "get", failed_get)

    with pytest.raises(GeocoderUnavailableError, match="unavailable"):
        geocoding.geocode_address("Some address")


def test_typed_address_falls_back_to_matching_photon_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def nominatim_miss(_address: str) -> dict[str, object]:
        raise AddressGeocodingError("not found")

    monkeypatch.setattr(geocoding, "geocode_address", nominatim_miss)
    monkeypatch.setattr(
        geocoding,
        "search_openstreetmap_places",
        lambda _query, limit: [
            {
                "full_address": "Jote Para, Matigara, West Bengal, India",
                "latitude": 26.709,
                "longitude": 88.375,
            }
        ][:limit],
    )

    assert geocoding.resolve_customer_address("Jote Para, Matigara") == {
        "full_address": "Jote Para, Matigara, West Bengal, India",
        "latitude": 26.709,
        "longitude": 88.375,
    }


def test_selected_osm_coordinates_must_be_inside_west_bengal() -> None:
    with pytest.raises(AddressGeocodingError, match="West Bengal"):
        geocoding.resolve_openstreetmap_coordinates(
            "Jote, West Bengal, India", 30.0, 88.0
        )


def test_map_pin_is_reverse_checked_to_be_in_west_bengal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, dict[str, object]]] = []

    def fake_get(url: str, **kwargs: object) -> httpx.Response:
        calls.append((url, kwargs["params"]))
        payload = (
            {
                "features": [
                    {
                        "properties": {
                            "state": "West Bengal",
                            "countrycode": "IN",
                        }
                    }
                ]
            }
            if url == geocoding.PHOTON_REVERSE_URL
            else {
                "features": [
                    {
                        "properties": {
                            "name": "Paschim Medinipur",
                            "state": "West Bengal",
                            "countrycode": "IN",
                            "extent": [87.0535, 22.9552, 87.8928, 21.765],
                        }
                    }
                ]
            }
        )
        return httpx.Response(
            200,
            request=httpx.Request("GET", url),
            json=payload,
        )

    monkeypatch.setattr(geocoding.httpx, "get", fake_get)

    assert geocoding.resolve_openstreetmap_coordinates(
        "Joteghanashyama, Paschim Medinipur, 721153",
        22.36,
        87.41,
        "map_pin",
    ) == {
        "full_address": "Joteghanashyama, Paschim Medinipur, 721153",
        "latitude": 22.36,
        "longitude": 87.41,
    }
    assert calls == [
        (
            geocoding.PHOTON_REVERSE_URL,
            {"lat": 22.36, "lon": 87.41, "lang": "en"},
        ),
        (
            geocoding.PHOTON_SEARCH_URL,
            {
                "q": "Paschim Medinipur, West Bengal, India",
                "bbox": "85.5,21.5,89.9,27.5",
                "countrycode": "IN",
                "limit": 10,
                "lang": "en",
            },
        ),
    ]


def test_map_pin_outside_address_area_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_get(url: str, **kwargs: object) -> httpx.Response:
        payload = (
            {
                "features": [
                    {
                        "properties": {
                            "state": "West Bengal",
                            "countrycode": "IN",
                        }
                    }
                ]
            }
            if url == geocoding.PHOTON_REVERSE_URL
            else {
                "features": [
                    {
                        "properties": {
                            "name": "Paschim Medinipur",
                            "state": "West Bengal",
                            "countrycode": "IN",
                            "extent": [87.0535, 22.9552, 87.8928, 21.765],
                        }
                    }
                ]
            }
        )
        return httpx.Response(
            200,
            request=httpx.Request("GET", url),
            json=payload,
        )

    monkeypatch.setattr(geocoding.httpx, "get", fake_get)

    with pytest.raises(AddressGeocodingError, match="outside Paschim Medinipur"):
        geocoding.resolve_openstreetmap_coordinates(
            "Joteghanashyama, Paschim Medinipur, 721153",
            22.5475,
            88.3636,
            "map_pin",
        )


def test_suggestion_endpoint_works_in_demo_mode(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(address_endpoints, "search_openstreetmap_places", lambda *_args: [])
    response = client.get("/api/addresses", params={"q": "Par"})
    assert response.status_code == 200
    suggestions = response.json()
    assert suggestions[0]["name"].startswith("Park")
    assert {"Park Street", "Park Circus"} <= {s["name"] for s in suggestions}
    first = suggestions[0]
    assert -90 <= first["latitude"] <= 90 and first["full_address"].endswith(first["pincode"])
    assert client.get(f"/api/addresses/{first['id']}").json() == first
    assert client.get("/api/addresses/ADDR-NOPE").status_code == 404


def test_typeahead_endpoint_returns_osm_suggestions_without_catalogue_insert(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    addresses_before = len(
        client.app.state.fleet_store.list_records("addresses")
    )
    monkeypatch.setattr(
        address_endpoints,
        "search_openstreetmap_places",
        lambda query, limit: [
            {
                "id": None,
                "source": "openstreetmap",
                "name": query,
                "full_address": f"{query}, Matigara, West Bengal, India",
                "district": "Matigara",
                "latitude": 26.709,
                "longitude": 88.375,
            }
        ][:limit],
    )

    response = client.get("/api/addresses", params={"q": "Jote"})

    assert response.status_code == 200
    suggestion = response.json()[0]
    assert suggestion["id"] is None
    assert suggestion["source"] == "openstreetmap"
    assert suggestion["full_address"] == "Jote, Matigara, West Bengal, India"
    assert suggestion["latitude"] == 26.709
    assert len(client.app.state.fleet_store.list_records("addresses")) == addresses_before


def test_order_uses_catalogue_coordinates_and_full_address(
    mysql_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, _, driver_id, _ = setup_hubs(mysql_client)
    monkeypatch.setattr(order_endpoints, "road_routes", fake_road_routes)
    park_street = next(
        record
        for record in mysql_client.app.state.fleet_store.list_records("addresses")
        if record["name"] == "Park Street"
    )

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


def test_order_accepts_selected_osm_place_without_adding_it_to_catalogue(
    mysql_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup_hubs(mysql_client)
    # Matigara is nearest the remote Mother Hub, so that hub needs its own driver and truck.
    remote_hub = next(
        f["id"] for f in mysql_client.get("/api/v1/facilities").json()
        if f["name"] == "Remote Mother Hub"
    )
    remote_driver = mysql_client.post(
        "/api/v1/drivers",
        json={"name": "Remote Hub Driver", "phone": "9876500002", "licence_number": "L-2",
              "experience_years": 4, "rating": 4.1, "status": "on_duty", "home_hub_id": remote_hub},
    ).json()
    mysql_client.post(
        "/api/v1/trucks",
        json={"registration_number": "WB-REMOTE-1", "vehicle_type": "van", "Payload": 900,
              "status": "idle", "driver_id": remote_driver["id"], "home_hub_id": remote_hub},
    )
    monkeypatch.setattr(order_endpoints, "road_routes", fake_road_routes)
    monkeypatch.setattr(
        order_endpoints,
        "resolve_customer_address",
        lambda _address: (_ for _ in ()).throw(
            AssertionError("Selected OSM coordinates should be used directly.")
        ),
    )

    response = mysql_client.post(
        "/api/orders",
        json={
            "order_id": reserve_order_id(mysql_client),
            "customer_name": "Free-form Address Customer",
            "mobile_number": "9876543223",
            "customer_address": "Jote Para, Matigara, West Bengal, India",
            "osm_latitude": 26.709,
            "osm_longitude": 88.375,
            "osm_location_method": "suggestion",
            "priority": "URGENT",
        },
    )

    assert response.status_code == 201, response.text
    order = response.json()
    assert order["customer_address"] == "Jote Para, Matigara, West Bengal, India"
    assert (order["customer_latitude"], order["customer_longitude"]) == (
        26.709,
        88.375,
    )
    addresses = mysql_client.app.state.fleet_store.list_records("addresses")
    assert not any("Jote Para" in item["full_address"] for item in addresses)


def test_delivery_assignment_uses_an_idle_truck_not_one_on_the_road(
    mysql_client: TestClient,
) -> None:
    hub = make_mother_hub(mysql_client)
    driver = mysql_client.post(
        "/api/v1/drivers",
        json={"name": "Hub Driver", "phone": "9876500001", "licence_number": "L-1",
              "experience_years": 3, "rating": 4.5, "status": "on_duty", "home_hub_id": hub},
    ).json()
    for status in ("on_road", "idle"):
        mysql_client.post(
            "/api/v1/trucks",
            json={"registration_number": f"WB-{status}", "vehicle_type": "van",
                  "Payload": 900, "status": status, "home_hub_id": hub},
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
