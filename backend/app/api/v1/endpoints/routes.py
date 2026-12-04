"""Route comparison and optimization endpoints (currently mock responses)."""

from typing import Literal

import os
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, status

from app.services.osm_network import (
    DEFAULT_ROAD_DATABASE,
    find_osm_alternative_routes_in_database,
    find_osm_route_in_database,
)
from app.schemas.routes import (
    NetworkAlternativeRoute,
    NetworkAlternativesResponse,
    NetworkRouteRequest,
    NetworkRouteResponse,
    RouteComparisonRequest,
    RouteComparisonResponse,
    RouteMetrics,
    RouteOptimizationRequest,
    RouteOptimizationResponse,
)
from app.repositories.facilities import list_facilities
from app.schemas.fleet import TierRoutePlan, TierRouteRequest, TierRouteStep

router = APIRouter(prefix="/routes", tags=["routes"])
OSM_NOTICE = (
    "Static OpenStreetMap route using posted or default road speeds. "
    "No live traffic, ML fuel prediction, or CO2 prediction is integrated yet."
)

MOCK_METRICS = {
    "fastest": RouteMetrics(
        estimated_distance_km=12.0,
        estimated_travel_time_minutes=25.0,
        estimated_fuel_consumption_liters=2.0,
        estimated_co2_emissions_kg=5.0,
    ),
    "greenest": RouteMetrics(
        estimated_distance_km=14.0,
        estimated_travel_time_minutes=32.0,
        estimated_fuel_consumption_liters=1.8,
        estimated_co2_emissions_kg=4.5,
    ),
    "balanced": RouteMetrics(
        estimated_distance_km=13.0,
        estimated_travel_time_minutes=28.0,
        estimated_fuel_consumption_liters=1.9,
        estimated_co2_emissions_kg=4.8,
    ),
}
MOCK_NOTICE = (
    "Synthetic connectivity-test values only; not calculated from road data or ML."
)
OPTIMIZE_RESPONSE_EXAMPLE = {
    "is_mock": True,
    "notice": MOCK_NOTICE,
    "source": "Kolkata",
    "destination": "Howrah",
    "selected_preference": "fastest",
    "optimized_route": MOCK_METRICS["fastest"].model_dump(),
}
COMPARE_RESPONSE_EXAMPLE = {
    "is_mock": True,
    "notice": MOCK_NOTICE,
    "source": "Kolkata",
    "destination": "Howrah",
    "fastest_route": MOCK_METRICS["fastest"].model_dump(),
    "greenest_route": MOCK_METRICS["greenest"].model_dump(),
    "balanced_route": MOCK_METRICS["balanced"].model_dump(),
}


def _route_metrics(
    preference: Literal["fastest", "greenest", "balanced"],
) -> RouteMetrics:
    return MOCK_METRICS[preference].model_copy()


@router.post(
    "/compare",
    response_model=RouteComparisonResponse,
    responses={
        200: {
            "content": {
                "application/json": {"example": COMPARE_RESPONSE_EXAMPLE}
            }
        }
    },
)
def compare_routes(request: RouteComparisonRequest) -> RouteComparisonResponse:
    """Return clearly identified synthetic values for API connectivity testing."""
    return RouteComparisonResponse(
        is_mock=True,
        notice=MOCK_NOTICE,
        source=request.source,
        destination=request.destination,
        fastest_route=_route_metrics("fastest"),
        greenest_route=_route_metrics("greenest"),
        balanced_route=_route_metrics("balanced"),
    )


@router.post(
    "/optimize",
    response_model=RouteOptimizationResponse,
    responses={
        200: {
            "content": {
                "application/json": {"example": OPTIMIZE_RESPONSE_EXAMPLE}
            }
        }
    },
)
def optimize_route(
    request: RouteOptimizationRequest,
) -> RouteOptimizationResponse:
    """Return synthetic values selected by preference, not a real optimization."""
    preference = request.optimization_preference
    return RouteOptimizationResponse(
        is_mock=True,
        notice=MOCK_NOTICE,
        source=request.source,
        destination=request.destination,
        selected_preference=preference,
        optimized_route=_route_metrics(preference),
    )


@router.post("/tier-plan", response_model=TierRoutePlan)
def plan_across_facility_tiers(
    body: TierRouteRequest,
    request: Request,
) -> TierRoutePlan:
    """Build a West Bengal handoff plan across the registered facility tiers."""
    facilities = list_facilities(request.app.state.fleet_store)
    by_id = {facility.id: facility for facility in facilities}
    origin = by_id.get(body.origin_facility_id)
    destination = by_id.get(body.destination_facility_id)
    if origin is None:
        raise HTTPException(status_code=404, detail=f"Unknown origin facility: {body.origin_facility_id}")
    if destination is None:
        raise HTTPException(status_code=404, detail=f"Unknown destination facility: {body.destination_facility_id}")

    def distance_to_destination(facility) -> float:
        return (facility.latitude - destination.latitude) ** 2 + (
            facility.longitude - destination.longitude
        ) ** 2

    # Hand off through the facility of each intermediate tier that is nearest the destination,
    # not simply the first one registered (which could be at the other end of the state).
    selected = [origin]
    low = min(origin.tier + 1, body.destination_tier)
    high = body.destination_tier
    for tier in range(low, high + 1):
        candidates = [facility for facility in facilities if facility.tier == tier]
        match = min(candidates, key=distance_to_destination, default=None)
        if match and match.id not in {facility.id for facility in selected}:
            selected.append(match)
    if destination.id not in {facility.id for facility in selected}:
        selected.append(destination)

    return TierRoutePlan(
        origin_facility_id=origin.id,
        destination_facility_id=destination.id,
        preference=body.preference,
        steps=[
            TierRouteStep(
                tier=facility.tier,
                facility_id=facility.id,
                facility_name=facility.name,
                facility_type=facility.facility_type,
            )
            for facility in selected
        ],
    )


@router.post(
    "/network",
    response_model=NetworkRouteResponse,
    responses={
        503: {"description": "OSM road graph has not been imported."},
        422: {"description": "No directed route exists for these coordinates."},
    },
)
def route_on_osm_network(
    request: NetworkRouteRequest,
) -> NetworkRouteResponse:
    """Route coordinate inputs over the locally imported static OSM graph."""
    database_path = Path(
        os.getenv("OSM_ROAD_DATABASE", str(DEFAULT_ROAD_DATABASE))
    )
    try:
        route = find_osm_route_in_database(
            database_path,
            request.source_latitude,
            request.source_longitude,
            request.destination_latitude,
            request.destination_longitude,
            request.preference,
        )
    except FileNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(error),
        ) from error
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(error),
        ) from error

    return NetworkRouteResponse(
        is_mock=False,
        notice=OSM_NOTICE,
        source=request.source,
        destination=request.destination,
        preference=route["preference"],
        distance_km=route["distance_km"],
        posted_speed_travel_time_minutes=route[
            "posted_speed_travel_time_minutes"
        ],
        source_snap_distance_km=route["source_snap_distance_km"],
        destination_snap_distance_km=route["destination_snap_distance_km"],
        fuel_consumption_liters=None,
        co2_emissions_kg=None,
        geometry=route["geometry"],
    )


@router.post(
    "/network/alternatives",
    response_model=NetworkAlternativesResponse,
    responses={
        503: {"description": "OSM road graph has not been imported."},
        422: {"description": "No directed route exists for these coordinates."},
    },
)
def route_alternatives_on_osm_network(
    request: NetworkRouteRequest,
) -> NetworkAlternativesResponse:
    """Up to three genuinely different road routes over the local OSM graph."""
    database_path = Path(
        os.getenv("OSM_ROAD_DATABASE", str(DEFAULT_ROAD_DATABASE))
    )
    try:
        routes = find_osm_alternative_routes_in_database(
            database_path,
            request.source_latitude,
            request.source_longitude,
            request.destination_latitude,
            request.destination_longitude,
            count=3,
        )
    except FileNotFoundError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(error),
        ) from error
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(error),
        ) from error
    return NetworkAlternativesResponse(
        is_mock=False,
        notice=OSM_NOTICE,
        source=request.source,
        destination=request.destination,
        routes=[
            NetworkAlternativeRoute(
                preference="fastest" if index == 0 else f"alternative-{index}",
                distance_km=route["distance_km"],
                posted_speed_travel_time_minutes=route[
                    "posted_speed_travel_time_minutes"
                ],
                geometry=route["geometry"],
            )
            for index, route in enumerate(routes)
        ],
    )
