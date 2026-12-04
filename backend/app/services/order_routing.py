"""Real-road routing used by customer order assignment."""

import math
import os
import sqlite3
from pathlib import Path
from typing import Any

import httpx

from app.core.config import get_settings
from app.services.address_catalog import AddressNotFoundError  # noqa: F401  (re-export)
from app.services.osm_network import (
    DEFAULT_ROAD_DATABASE,
    find_osm_alternative_routes_in_database,
    find_osm_route_in_database,
)


class RoadRouteUnavailableError(RuntimeError):
    """No road route could be obtained from the imported OSM network."""


def haversine_km(
    first: tuple[float, float], second: tuple[float, float]
) -> float:
    """Calculate great-circle distance between latitude/longitude coordinates."""
    lat1, lat2 = math.radians(first[0]), math.radians(second[0])
    delta_lat = lat2 - lat1
    delta_lon = math.radians(second[1] - first[1])
    arc = (
        math.sin(delta_lat / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(delta_lon / 2) ** 2
    )
    return 12742 * math.asin(math.sqrt(min(1.0, arc)))


def road_route(
    source: tuple[float, float], destination: tuple[float, float]
) -> dict[str, Any]:
    """Prefer the imported OSM graph, then use the configured OSRM road service."""
    settings = get_settings()
    database_path = Path(
        os.getenv("OSM_ROAD_DATABASE", str(DEFAULT_ROAD_DATABASE))
    )
    try:
        route = find_osm_route_in_database(
            database_path, source[0], source[1], destination[0], destination[1], "fastest"
        )
        route.pop("node_path", None)
        return {**route, "source": "OSM"}
    except (FileNotFoundError, ValueError, sqlite3.Error):
        pass

    coordinate_path = (
        f"{source[1]},{source[0]};{destination[1]},{destination[0]}"
    )
    try:
        response = httpx.get(
            f"{settings.routing_url.rstrip('/')}/{coordinate_path}",
            params={"overview": "full", "geometries": "geojson", "steps": "false"},
            headers={"User-Agent": settings.geocoder_user_agent},
            timeout=15,
        )
        response.raise_for_status()
    except httpx.HTTPError as error:
        raise RoadRouteUnavailableError(
            "The road-routing service is unavailable. Try again later."
        ) from error

    try:
        payload: Any = response.json()
        route = payload["routes"][0]
        coordinates = route["geometry"]["coordinates"]
        distance_m = float(route["distance"])
        duration_s = float(route["duration"])
        geometry = [[float(latitude), float(longitude)] for longitude, latitude in coordinates]
    except (IndexError, KeyError, TypeError, ValueError) as error:
        raise RoadRouteUnavailableError(
            "The road-routing service returned no usable road route."
        ) from error
    if (
        not geometry
        or not math.isfinite(distance_m)
        or not math.isfinite(duration_s)
        or distance_m < 0
        or duration_s < 0
    ):
        raise RoadRouteUnavailableError(
            "The road-routing service returned invalid route metrics."
        )
    return {
        "distance_km": distance_m / 1000,
        "posted_speed_travel_time_minutes": duration_s / 60,
        "geometry": geometry,
        "source": "OSRM",
    }


def road_routes(
    source: tuple[float, float],
    destination: tuple[float, float],
    limit: int = 3,
) -> list[dict[str, Any]]:
    """Return distinct real road routes from local OSM or OSRM, when available."""
    if limit < 1:
        raise ValueError("Route limit must be at least one.")

    database_path = Path(
        os.getenv("OSM_ROAD_DATABASE", str(DEFAULT_ROAD_DATABASE))
    )
    local_routes: list[dict[str, Any]] = []
    seen_geometries: set[tuple[tuple[float, float], ...]] = set()
    # Genuinely different roads first (each one avoids the previous roads);
    # the fastest/shortest pair below fills in when that search finds nothing.
    try:
        alternatives = find_osm_alternative_routes_in_database(
            database_path,
            source[0],
            source[1],
            destination[0],
            destination[1],
            count=min(limit, 3),
        )
    except (FileNotFoundError, ValueError, sqlite3.Error):
        alternatives = []
    for index, route in enumerate(alternatives):
        route.pop("node_path", None)
        geometry = [tuple(point) for point in route["geometry"]]
        if geometry:
            seen_geometries.add(tuple(geometry))
            local_routes.append(
                {
                    "distance_km": route["distance_km"],
                    "posted_speed_travel_time_minutes": route[
                        "posted_speed_travel_time_minutes"
                    ],
                    "geometry": route["geometry"],
                    "source": "OSM",
                    "preference": "fastest" if index == 0 else f"alternative-{index}",
                }
            )
    for preference in ("fastest", "shortest"):
        try:
            route = find_osm_route_in_database(
                database_path,
                source[0],
                source[1],
                destination[0],
                destination[1],
                preference,
            )
        except (FileNotFoundError, ValueError, sqlite3.Error):
            continue
        geometry = [tuple(point) for point in route["geometry"]]
        if not geometry or tuple(geometry) in seen_geometries:
            continue
        seen_geometries.add(tuple(geometry))
        local_routes.append(
            {
                "distance_km": route["distance_km"],
                "posted_speed_travel_time_minutes": route[
                    "posted_speed_travel_time_minutes"
                ],
                "geometry": route["geometry"],
                "source": "OSM",
                "preference": preference,
            }
        )
    if local_routes:
        return local_routes[:limit]

    settings = get_settings()
    coordinate_path = f"{source[1]},{source[0]};{destination[1]},{destination[0]}"
    try:
        response = httpx.get(
            f"{settings.routing_url.rstrip('/')}/{coordinate_path}",
            params={
                "overview": "full",
                "geometries": "geojson",
                "steps": "false",
                "alternatives": str(limit),
            },
            headers={"User-Agent": settings.geocoder_user_agent},
            timeout=15,
        )
        response.raise_for_status()
    except httpx.HTTPError as error:
        raise RoadRouteUnavailableError(
            "The road-routing service is unavailable. Try again later."
        ) from error

    try:
        payload: Any = response.json()
        routes = payload["routes"]
        if not isinstance(routes, list):
            raise TypeError("Routes must be a list.")
        results: list[dict[str, Any]] = []
        seen_geometries.clear()
        for route in routes[:limit]:
            coordinates = route["geometry"]["coordinates"]
            geometry = [
                (float(latitude), float(longitude))
                for longitude, latitude in coordinates
            ]
            distance_m = float(route["distance"])
            duration_s = float(route["duration"])
            if (
                not geometry
                or not math.isfinite(distance_m)
                or not math.isfinite(duration_s)
                or distance_m < 0
                or duration_s < 0
                or any(
                    not math.isfinite(latitude)
                    or not math.isfinite(longitude)
                    or not -90 <= latitude <= 90
                    or not -180 <= longitude <= 180
                    for latitude, longitude in geometry
                )
            ):
                raise ValueError("A route has invalid geometry or metrics.")
            geometry_key = tuple(geometry)
            if geometry_key in seen_geometries:
                continue
            seen_geometries.add(geometry_key)
            results.append(
                {
                    "distance_km": distance_m / 1000,
                    "posted_speed_travel_time_minutes": duration_s / 60,
                    "geometry": [list(point) for point in geometry],
                    "source": "OSRM",
                }
            )
    except (IndexError, KeyError, TypeError, ValueError) as error:
        raise RoadRouteUnavailableError(
            "The road-routing service returned no usable route alternatives."
        ) from error
    if not results:
        raise RoadRouteUnavailableError(
            "The road-routing service returned no usable route alternatives."
        )
    return results


_TURN_WORDS = {
    "left": "Turn left",
    "right": "Turn right",
    "slight left": "Bear left",
    "slight right": "Bear right",
    "sharp left": "Turn sharp left",
    "sharp right": "Turn sharp right",
    "uturn": "Make a U-turn",
    "straight": "Continue straight",
}


def _step_text(step: dict[str, Any]) -> str:
    """Plain-English instruction from an OSRM step (OSRM sends maneuvers, not sentences)."""
    maneuver = step.get("maneuver") or {}
    kind = maneuver.get("type", "")
    modifier = maneuver.get("modifier", "")
    road = step.get("name") or ""
    on_road = f" onto {road}" if road else ""
    if kind == "depart":
        return f"Start{' on ' + road if road else ''}"
    if kind == "arrive":
        return "Arrive at the stop"
    if kind in ("roundabout", "rotary"):
        exit_number = maneuver.get("exit")
        return f"At the roundabout, take exit {exit_number}{on_road}" if exit_number else f"Enter the roundabout{on_road}"
    if kind == "merge":
        return f"Merge{on_road}"
    if kind in ("on ramp", "off ramp"):
        return f"Take the ramp{on_road}"
    if kind == "fork":
        return f"Keep {modifier.split()[-1]} at the fork{on_road}" if modifier else f"Keep going at the fork{on_road}"
    base = _TURN_WORDS.get(modifier, "Continue")
    if kind in ("new name", "continue") and modifier in ("", "straight"):
        return f"Continue{' on ' + road if road else ''}"
    return f"{base}{on_road}"


def road_directions(points: list[tuple[float, float]]) -> list[dict[str, Any]]:
    """Turn-by-turn steps through the given (lat, lon) stops from the OSRM road service.

    The imported local OSM graph has no turn data, so this always asks OSRM and
    needs internet. Raises RoadRouteUnavailableError when it cannot answer.
    """
    if len(points) < 2:
        return []
    settings = get_settings()
    coordinate_path = ";".join(f"{lon},{lat}" for lat, lon in points)
    try:
        response = httpx.get(
            f"{settings.routing_url.rstrip('/')}/{coordinate_path}",
            params={"overview": "false", "steps": "true"},
            headers={"User-Agent": settings.geocoder_user_agent},
            timeout=15,
        )
        response.raise_for_status()
        legs = response.json()["routes"][0]["legs"]
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as error:
        raise RoadRouteUnavailableError(
            "Turn-by-turn directions are unavailable right now."
        ) from error
    steps: list[dict[str, Any]] = []
    for leg_index, leg in enumerate(legs):
        for step in leg.get("steps", []):
            kind = (step.get("maneuver") or {}).get("type")
            # Skip the "arrive" of a middle stop's duplicate "depart" noise; keep text simple.
            if kind == "depart" and leg_index > 0:
                continue
            steps.append(
                {
                    "instruction": _step_text(step),
                    "distance_m": round(float(step.get("distance", 0))),
                    "road": step.get("name") or None,
                    "leg": leg_index,
                }
            )
    return steps
