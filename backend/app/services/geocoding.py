"""Resolve free-form customer addresses without adding them to the address catalogue."""

import math
import re
import threading
import time
from typing import Any

import httpx

from app.core.config import get_settings
from app.services.pincodes import extract_pincode, pincode_point

WEST_BENGAL_BOUNDS = (21.5, 85.5, 27.5, 89.9)
# Photon suggestions are biased towards Kolkata so West Bengal places rank first.
KOLKATA_BIAS = (22.5726, 88.3639)
# Results at these levels are a whole state/district, not a delivery location.
COARSE_PLACE_TYPES = {"state", "country", "county", "state_district", "region", "administrative"}
PHOTON_SEARCH_URL = "https://photon.komoot.io/api/"
PHOTON_REVERSE_URL = "https://photon.komoot.io/reverse"

# photon.komoot.io is a free public service: keep at most one request per second
# and remember recent answers for a few minutes instead of asking again.
_MIN_PHOTON_INTERVAL = 1.0
_PHOTON_CACHE_TTL = 600.0
_photon_lock = threading.Lock()
_photon_last_call = 0.0
_photon_cache: dict[tuple[Any, ...], tuple[float, dict[str, Any]]] = {}


class AddressGeocodingError(ValueError):
    """The geocoder could not find a delivery location in West Bengal."""


class GeocoderUnavailableError(RuntimeError):
    """The configured geocoding service could not return a usable response."""


def _photon_get(url: str, params: dict[str, Any]) -> dict[str, Any]:
    """One rate-limited, briefly cached GET against the public Photon geocoder."""
    global _photon_last_call
    key = (url, tuple(sorted((name, str(value)) for name, value in params.items())))
    with _photon_lock:
        cached = _photon_cache.get(key)
        if cached and time.monotonic() - cached[0] < _PHOTON_CACHE_TTL:
            return cached[1]
        wait = _MIN_PHOTON_INTERVAL - (time.monotonic() - _photon_last_call)
        if wait > 0:
            time.sleep(wait)
        try:
            response = httpx.get(
                url,
                params=params,
                headers={"User-Agent": get_settings().geocoder_user_agent},
                timeout=8,
            )
            response.raise_for_status()
            payload = response.json()
        except httpx.HTTPError as error:
            _photon_last_call = time.monotonic()
            raise GeocoderUnavailableError(
                "OpenStreetMap address lookup is unavailable. Try again later."
            ) from error
        except ValueError as error:
            _photon_last_call = time.monotonic()
            raise GeocoderUnavailableError(
                "OpenStreetMap returned an invalid address response."
            ) from error
        _photon_last_call = time.monotonic()
    features = payload.get("features") if isinstance(payload, dict) else None
    if not isinstance(features, list):
        raise GeocoderUnavailableError(
            "OpenStreetMap returned an invalid address response."
        )
    with _photon_lock:
        _photon_cache[key] = (time.monotonic(), payload)
    return payload


def _search_terms(query: str) -> list[str]:
    return [
        term
        for term in re.findall(r"\w+", query.casefold())
        if term not in {"west", "bengal", "india"}
    ]


def _terms_match(searchable_text: str, terms: list[str]) -> bool:
    """Every term but the last must appear; the last (still typed) must start a word."""
    if not terms:
        return True
    for term in terms[:-1]:
        if term not in searchable_text:
            return False
    last = terms[-1]
    return any(word.startswith(last) for word in re.findall(r"\w+", searchable_text))


def _parse_feature(feature: Any) -> dict[str, Any] | None:
    """One Photon feature as an address suggestion, or None when it is not usable.

    Only named places inside West Bengal pass; whole states and districts are not
    delivery locations. The returned ``_searchable`` text is for matching and is
    removed before the suggestion is handed out.
    """
    min_latitude, min_longitude, max_latitude, max_longitude = WEST_BENGAL_BOUNDS
    try:
        properties = feature["properties"]
        coordinates = feature["geometry"]["coordinates"]
        longitude = float(coordinates[0])
        latitude = float(coordinates[1])
        name = str(
            properties.get("name")
            or properties.get("street")
            or properties.get("locality")
            or properties.get("city")
            or ""
        ).strip()
        state = str(properties.get("state", "")).strip()
        country_code = str(properties.get("countrycode", "")).strip()
        place_type = str(properties.get("type", "")).casefold()
        osm_value = str(properties.get("osm_value", "")).casefold()
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        return None
    if (
        not name
        or place_type in COARSE_PLACE_TYPES
        or osm_value in COARSE_PLACE_TYPES
        or " ".join(re.findall(r"\w+", name.casefold())) in {"west bengal", "india"}
        or state.casefold() != "west bengal"
        or country_code.upper() != "IN"
        or not math.isfinite(latitude)
        or not math.isfinite(longitude)
        or not min_latitude <= latitude <= max_latitude
        or not min_longitude <= longitude <= max_longitude
    ):
        return None

    address_parts: list[str] = []
    seen_parts: set[str] = set()
    for value in (
        name,
        properties.get("street"),
        properties.get("locality"),
        properties.get("district"),
        properties.get("city"),
        properties.get("county"),
        state,
        properties.get("postcode"),
        properties.get("country"),
    ):
        part = str(value or "").strip()
        normalized = part.casefold()
        if part and normalized not in seen_parts:
            address_parts.append(part)
            seen_parts.add(normalized)
    return {
        "id": None,
        "name": name,
        "full_address": ", ".join(address_parts),
        "source": "openstreetmap",
        "locality": str(properties.get("locality") or ""),
        "city": str(properties.get("city") or ""),
        "district": str(properties.get("district") or properties.get("county") or ""),
        "pincode": str(properties.get("postcode") or ""),
        "latitude": latitude,
        "longitude": longitude,
        "_searchable": " ".join(
            str(properties.get(key, ""))
            for key in ("name", "street", "locality", "district", "city", "county", "postcode")
        ).casefold(),
    }


def search_openstreetmap_places(query: str, limit: int = 8) -> list[dict[str, Any]]:
    """Fetch Photon (OpenStreetMap) suggestions restricted to West Bengal.

    The typed text goes first, biased towards Kolkata, because appending
    "West Bengal, India" stops Photon from matching the still-being-typed last
    word ("mohis" would no longer match "Mohishgote"). When nothing usable comes
    back the query is retried with the state suffix, which helps Photon resolve
    short or misspelt fragments inside West Bengal.
    """
    min_latitude, min_longitude, max_latitude, max_longitude = WEST_BENGAL_BOUNDS
    query = query.strip()
    terms = _search_terms(query)
    seen_addresses: set[str] = set()
    attempts = [query]
    suffixed = f"{query}, West Bengal, India"
    if query.casefold() != suffixed.casefold():
        attempts.append(suffixed)
    for text in attempts:
        payload = _photon_get(
            PHOTON_SEARCH_URL,
            {
                "q": text,
                "lat": KOLKATA_BIAS[0],
                "lon": KOLKATA_BIAS[1],
                "location_bias_scale": 0.7,
                "bbox": (
                    f"{min_longitude},{min_latitude},"
                    f"{max_longitude},{max_latitude}"
                ),
                "countrycode": "IN",
                "limit": 10,
                "lang": "en",
            },
        )
        suggestions: list[dict[str, Any]] = []
        for feature in payload["features"]:
            suggestion = _parse_feature(feature)
            if suggestion is None:
                continue
            searchable_text = suggestion.pop("_searchable")
            if not _terms_match(searchable_text, terms):
                continue
            key = suggestion["full_address"].casefold()
            if key in seen_addresses:
                continue
            seen_addresses.add(key)
            suggestions.append(suggestion)
            if len(suggestions) == limit:
                break
        if suggestions:
            return suggestions
    return []


def reverse_openstreetmap(latitude: float, longitude: float) -> dict[str, Any]:
    """Find the nearest named place to a map point, for a click-pinned address."""
    min_latitude, min_longitude, max_latitude, max_longitude = WEST_BENGAL_BOUNDS
    if (
        not math.isfinite(latitude)
        or not math.isfinite(longitude)
        or not min_latitude <= latitude <= max_latitude
        or not min_longitude <= longitude <= max_longitude
    ):
        raise AddressGeocodingError(
            "The pinned location must be inside West Bengal."
        )
    payload = _photon_get(
        PHOTON_REVERSE_URL,
        {"lat": latitude, "lon": longitude, "lang": "en"},
    )
    for feature in payload["features"]:
        suggestion = _parse_feature(feature)
        if suggestion is None:
            continue
        suggestion.pop("_searchable", None)
        # Keep the exact point the user pinned, with the address found there.
        suggestion.update(source="map_pin", latitude=latitude, longitude=longitude)
        return suggestion
    raise AddressGeocodingError(
        "OpenStreetMap does not know this spot. Type the address and pin the map again."
    )


def resolve_openstreetmap_coordinates(
    address: str,
    latitude: float,
    longitude: float,
    location_method: str = "suggestion",
) -> dict[str, Any]:
    """Resolve a selected OSM suggestion or verify a manually pinned map location."""
    min_latitude, min_longitude, max_latitude, max_longitude = WEST_BENGAL_BOUNDS
    if (
        not math.isfinite(latitude)
        or not math.isfinite(longitude)
        or not min_latitude <= latitude <= max_latitude
        or not min_longitude <= longitude <= max_longitude
    ):
        raise AddressGeocodingError(
            "Choose an OpenStreetMap suggestion located in West Bengal."
        )
    if location_method == "map_pin":
        payload = _photon_get(
            PHOTON_REVERSE_URL,
            {"lat": latitude, "lon": longitude, "lang": "en"},
        )
        features = payload["features"]
        west_bengal_features = [
            feature
            for feature in features
            if isinstance(feature, dict)
            and isinstance(feature.get("properties"), dict)
            and str(feature["properties"].get("state", "")).casefold()
            == "west bengal"
            and str(feature["properties"].get("countrycode", "")).upper() == "IN"
        ]
        if not west_bengal_features:
            raise AddressGeocodingError(
                "The pinned location must be inside West Bengal."
            )
        area_hint = _address_area_hint(address)
        if area_hint:
            area_extent = _openstreetmap_area_extent(area_hint)
            if area_extent is not None:
                min_area_latitude, min_area_longitude, max_area_latitude, max_area_longitude = area_extent
                if not (
                    min_area_latitude <= latitude <= max_area_latitude
                    and min_area_longitude <= longitude <= max_area_longitude
                ):
                    raise AddressGeocodingError(
                        f"The map pin is outside {area_hint}. Move it to the address's area."
                    )
    return {
        "full_address": address.strip(),
        "latitude": latitude,
        "longitude": longitude,
    }


def _address_area_hint(address: str) -> str | None:
    parts = address.split(",")
    for part in reversed(parts[1:]):
        value = re.sub(r"\b\d{6}\b", "", part, flags=re.IGNORECASE)
        value = re.sub(r"\b(?:west bengal|india)\b", "", value, flags=re.IGNORECASE)
        value = " ".join(value.split()).strip(" -")
        if value:
            return value
    return None


def _openstreetmap_area_extent(
    area_name: str,
) -> tuple[float, float, float, float] | None:
    min_latitude, min_longitude, max_latitude, max_longitude = WEST_BENGAL_BOUNDS
    normalized_hint = " ".join(re.findall(r"\w+", area_name.casefold()))
    lookup_name = area_name
    if normalized_hint == "west midnapore":
        lookup_name = "Paschim Medinipur"
        normalized_hint = "paschim medinipur"
    try:
        features = _photon_get(
            PHOTON_SEARCH_URL,
            {
                "q": f"{lookup_name}, West Bengal, India",
                "bbox": (
                    f"{min_longitude},{min_latitude},"
                    f"{max_longitude},{max_latitude}"
                ),
                "countrycode": "IN",
                "limit": 10,
                "lang": "en",
            },
        )["features"]
    except GeocoderUnavailableError as error:
        raise GeocoderUnavailableError(
            "OpenStreetMap could not verify the address area. Try again."
        ) from error
    for feature in features:
        try:
            properties = feature["properties"]
            extent = properties["extent"]
            name = " ".join(
                re.findall(r"\w+", str(properties.get("name", "")).casefold())
            )
            state = str(properties.get("state", "")).casefold()
            country_code = str(properties.get("countrycode", "")).upper()
            if (
                normalized_hint not in name
                or state != "west bengal"
                or country_code != "IN"
                or len(extent) != 4
            ):
                continue
            min_lon, first_lat, max_lon, second_lat = map(float, extent)
        except (AttributeError, IndexError, KeyError, TypeError, ValueError):
            continue
        if all(math.isfinite(value) for value in (min_lon, first_lat, max_lon, second_lat)):
            return (
                min(first_lat, second_lat),
                min_lon,
                max(first_lat, second_lat),
                max_lon,
            )
    return None


def geocode_address(address: str) -> dict[str, Any]:
    """Resolve an address at order submission using a Nominatim-compatible service."""
    settings = get_settings()
    try:
        response = httpx.get(
            settings.geocoder_url,
            params={
                "q": address,
                "format": "jsonv2",
                "addressdetails": 1,
                "limit": 5,
                "countrycodes": "in",
            },
            headers={"User-Agent": settings.geocoder_user_agent},
            timeout=10,
        )
        response.raise_for_status()
        results = response.json()
    except httpx.HTTPError as error:
        raise GeocoderUnavailableError(
            "The address lookup service is unavailable. Try again later."
        ) from error
    except ValueError as error:
        raise GeocoderUnavailableError(
            "The address lookup service returned an invalid response."
        ) from error

    if not isinstance(results, list):
        raise GeocoderUnavailableError(
            "The address lookup service returned an invalid response."
        )

    min_latitude, min_longitude, max_latitude, max_longitude = WEST_BENGAL_BOUNDS
    for result in results:
        try:
            latitude = float(result["lat"])
            longitude = float(result["lon"])
            details = result.get("address") or {}
            state = str(details.get("state", "")).casefold()
            country_code = str(details.get("country_code", "")).casefold()
            display_name = str(result["display_name"]).strip()
            result_kind = str(
                result.get("addresstype") or result.get("type") or ""
            ).casefold()
        except (AttributeError, KeyError, TypeError, ValueError):
            continue

        if (
            not display_name
            or result_kind in COARSE_PLACE_TYPES
            or not math.isfinite(latitude)
            or not math.isfinite(longitude)
            or not -90 <= latitude <= 90
            or not -180 <= longitude <= 180
            or not min_latitude <= latitude <= max_latitude
            or not min_longitude <= longitude <= max_longitude
            or (state and "west bengal" not in state)
            or (country_code and country_code != "in")
        ):
            continue

        return {
            "full_address": display_name,
            "latitude": latitude,
            "longitude": longitude,
        }

    raise AddressGeocodingError(
        "Could not locate this typed address in West Bengal. Select an OpenStreetMap suggestion or check the spelling."
    )


LANDMARK_RADIUS_KM = 30.0


def _distance_km(first: tuple[float, float], second: tuple[float, float]) -> float:
    lat1, lat2 = math.radians(first[0]), math.radians(second[0])
    arc = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2)
        * math.sin(math.radians(second[1] - first[1]) / 2) ** 2
    )
    return 12742 * math.asin(math.sqrt(min(1.0, arc)))


def find_landmark_near(
    landmark: str, centre: tuple[float, float], radius_km: float = LANDMARK_RADIUS_KM
) -> dict[str, Any] | None:
    """Look a landmark (school, temple, market...) up near a known point.

    Photon is biased towards `centre`, and only results within `radius_km` of it
    that are not whole states or districts are accepted, so a landmark with a
    common name cannot pull the order to another part of the state.
    """
    landmark = landmark.strip()
    if not landmark:
        return None
    try:
        features = _photon_get(
            PHOTON_SEARCH_URL,
            {
                "q": landmark,
                "lat": centre[0],
                "lon": centre[1],
                "location_bias_scale": 0.5,
                "countrycode": "IN",
                "limit": 10,
                "lang": "en",
            },
        )["features"]
    except GeocoderUnavailableError:
        return None
    if not isinstance(features, list):
        return None
    for feature in features:
        try:
            properties = feature["properties"]
            longitude, latitude = map(float, feature["geometry"]["coordinates"][:2])
            kind = {
                str(properties.get("type", "")).casefold(),
                str(properties.get("osm_value", "")).casefold(),
            }
            state = str(properties.get("state", "")).casefold()
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        if (
            kind & COARSE_PLACE_TYPES
            or (state and state != "west bengal")
            or not math.isfinite(latitude)
            or not math.isfinite(longitude)
            or _distance_km(centre, (latitude, longitude)) > radius_km
        ):
            continue
        name = str(properties.get("name") or landmark).strip()
        return {"name": name, "latitude": latitude, "longitude": longitude}
    return None


def resolve_customer_address(address: str, landmark: str | None = None) -> dict[str, Any]:
    """Try Nominatim, then Photon, then the pincode, refined by a landmark.

    A typed address the map data does not know (a small village) is placed at
    its pincode area instead of being rejected or guessed from a state-wide
    result. If a landmark was given, it is then searched for near that pincode
    area and, when found, replaces the area point. Without a usable pincode the
    original "not found" error is raised.
    """
    try:
        return geocode_address(address)
    except AddressGeocodingError as not_found:
        try:
            suggestions = search_openstreetmap_places(address, limit=1)
        except GeocoderUnavailableError:
            suggestions = []
        if suggestions:
            suggestion = suggestions[0]
            return {
                "full_address": suggestion["full_address"],
                "latitude": suggestion["latitude"],
                "longitude": suggestion["longitude"],
            }
        pincode = extract_pincode(address)
        point = pincode_point(pincode) if pincode else None
        if point is None:
            raise not_found
        result = {
            "full_address": address.strip(),
            "latitude": point[0],
            "longitude": point[1],
            "location_method": "pincode",
        }
        found = find_landmark_near(landmark, point) if landmark else None
        if found is not None:
            result.update(
                full_address=f"{address.strip()} (near {found['name']})",
                latitude=found["latitude"],
                longitude=found["longitude"],
                location_method="landmark",
            )
        return result
