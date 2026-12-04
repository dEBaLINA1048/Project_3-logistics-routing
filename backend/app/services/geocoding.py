"""Resolve free-form customer addresses without adding them to the address catalogue."""

import math
import re
from typing import Any

import httpx

from app.core.config import get_settings

WEST_BENGAL_BOUNDS = (21.5, 85.5, 27.5, 89.9)
PHOTON_SEARCH_URL = "https://photon.komoot.io/api/"
PHOTON_REVERSE_URL = "https://photon.komoot.io/reverse"


class AddressGeocodingError(ValueError):
    """The geocoder could not find a delivery location in West Bengal."""


class GeocoderUnavailableError(RuntimeError):
    """The configured geocoding service could not return a usable response."""


def search_openstreetmap_places(query: str, limit: int = 8) -> list[dict[str, Any]]:
    """Fetch Photon (OpenStreetMap) suggestions restricted to West Bengal."""
    min_latitude, min_longitude, max_latitude, max_longitude = WEST_BENGAL_BOUNDS
    try:
        response = httpx.get(
            PHOTON_SEARCH_URL,
            params={
                "q": f"{query.strip()}, West Bengal, India",
                "bbox": (
                    f"{min_longitude},{min_latitude},"
                    f"{max_longitude},{max_latitude}"
                ),
                "countrycode": "IN",
                "limit": min(limit, 10),
                "lang": "en",
            },
            headers={"User-Agent": get_settings().geocoder_user_agent},
            timeout=8,
        )
        response.raise_for_status()
        payload = response.json()
    except httpx.HTTPError as error:
        raise GeocoderUnavailableError(
            "OpenStreetMap address suggestions are unavailable. Try again later."
        ) from error
    except ValueError as error:
        raise GeocoderUnavailableError(
            "OpenStreetMap returned an invalid address-suggestion response."
        ) from error

    features = payload.get("features") if isinstance(payload, dict) else None
    if not isinstance(features, list):
        raise GeocoderUnavailableError(
            "OpenStreetMap returned an invalid address-suggestion response."
        )

    suggestions: list[dict[str, Any]] = []
    seen_addresses: set[str] = set()
    search_terms = [
        term
        for term in re.findall(r"\w+", query.casefold())
        if term not in {"west", "bengal", "india"}
    ]
    for feature in features:
        try:
            properties = feature["properties"]
            coordinates = feature["geometry"]["coordinates"]
            longitude = float(coordinates[0])
            latitude = float(coordinates[1])
            name = str(
                properties.get("name")
                or properties.get("street")
                or properties.get("city")
                or ""
            ).strip()
            state = str(properties.get("state", "")).strip()
            country_code = str(properties.get("countrycode", "")).strip()
            searchable_text = " ".join(
                str(properties.get(key, ""))
                for key in (
                    "name",
                    "street",
                    "locality",
                    "district",
                    "city",
                    "county",
                    "postcode",
                )
            ).casefold()
            place_type = str(properties.get("type", "")).casefold()
        except (AttributeError, IndexError, KeyError, TypeError, ValueError):
            continue
        if (
            not name
            or place_type == "state"
            or (search_terms and not all(term in searchable_text for term in search_terms))
            or state.casefold() != "west bengal"
            or country_code.upper() != "IN"
            or not math.isfinite(latitude)
            or not math.isfinite(longitude)
            or not min_latitude <= latitude <= max_latitude
            or not min_longitude <= longitude <= max_longitude
        ):
            continue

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
        full_address = ", ".join(address_parts)
        normalized_address = full_address.casefold()
        if normalized_address in seen_addresses:
            continue
        seen_addresses.add(normalized_address)
        suggestions.append(
            {
                "id": None,
                "name": name,
                "full_address": full_address,
                "source": "openstreetmap",
                "locality": str(properties.get("locality") or ""),
                "city": str(properties.get("city") or ""),
                "district": str(properties.get("district") or properties.get("county") or ""),
                "pincode": str(properties.get("postcode") or ""),
                "latitude": latitude,
                "longitude": longitude,
            }
        )
        if len(suggestions) == limit:
            break
    return suggestions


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
        try:
            response = httpx.get(
                PHOTON_REVERSE_URL,
                params={"lat": latitude, "lon": longitude, "lang": "en"},
                headers={"User-Agent": get_settings().geocoder_user_agent},
                timeout=8,
            )
            response.raise_for_status()
            payload = response.json()
        except httpx.HTTPError as error:
            raise GeocoderUnavailableError(
                "OpenStreetMap could not verify the pinned location. Try again."
            ) from error
        except ValueError as error:
            raise GeocoderUnavailableError(
                "OpenStreetMap returned an invalid pinned-location response."
            ) from error

        features = payload.get("features") if isinstance(payload, dict) else None
        if not isinstance(features, list):
            raise GeocoderUnavailableError(
                "OpenStreetMap returned an invalid pinned-location response."
            )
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
        response = httpx.get(
            PHOTON_SEARCH_URL,
            params={
                "q": f"{lookup_name}, West Bengal, India",
                "bbox": (
                    f"{min_longitude},{min_latitude},"
                    f"{max_longitude},{max_latitude}"
                ),
                "countrycode": "IN",
                "limit": 10,
                "lang": "en",
            },
            headers={"User-Agent": get_settings().geocoder_user_agent},
            timeout=8,
        )
        response.raise_for_status()
        payload = response.json()
    except httpx.HTTPError as error:
        raise GeocoderUnavailableError(
            "OpenStreetMap could not verify the address area. Try again."
        ) from error
    except ValueError as error:
        raise GeocoderUnavailableError(
            "OpenStreetMap returned an invalid address-area response."
        ) from error

    features = payload.get("features") if isinstance(payload, dict) else None
    if not isinstance(features, list):
        raise GeocoderUnavailableError(
            "OpenStreetMap returned an invalid address-area response."
        )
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
        except (AttributeError, KeyError, TypeError, ValueError):
            continue

        if (
            not display_name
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


def resolve_customer_address(address: str) -> dict[str, Any]:
    """Try Nominatim first, then Photon for typed addresses not found by Nominatim."""
    try:
        return geocode_address(address)
    except AddressGeocodingError as not_found:
        try:
            suggestions = search_openstreetmap_places(address, limit=1)
        except GeocoderUnavailableError:
            raise not_found
        if not suggestions:
            raise not_found
        suggestion = suggestions[0]
        return {
            "full_address": suggestion["full_address"],
            "latitude": suggestion["latitude"],
            "longitude": suggestion["longitude"],
        }
