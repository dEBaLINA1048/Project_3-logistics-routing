"""PostgreSQL-backed customer order generation, assignment, and routing."""

import logging
import re
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from sqlalchemy import or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.models import (
    DriverRecord,
    MotherHubRecord,
    OrderIdReservationRecord,
    OrderRecord,
    OrderRouteRecord,
    SubHubRecord,
    TruckRecord,
    TripRecord,
)
from app.repositories.store import FleetStore
from app.services.address_catalog import AddressNotFoundError, resolve_address
from app.services.pricing import price_quote
from app.services.geocoding import (
    AddressGeocodingError,
    GeocoderUnavailableError,
    resolve_customer_address,
    resolve_openstreetmap_coordinates,
)
from app.services.order_trips import (
    ALLOWED_STATUS_CHANGES,
    finish_order_trip,
    start_order_trip,
    trip_for_order,
)
from app.schemas.orders import (
    GeneratedOrderId,
    HubResponse,
    DirectionStep,
    OrderCreate,
    OrderDirectionsResponse,
    OrderQuoteRequest,
    OrderQuoteResponse,
    OrderResponse,
    OrderRouteResponse,
    OrderStatusUpdate,
)
from app.services.order_routing import (
    RoadRouteUnavailableError,
    haversine_km,
    road_directions,
    road_route,
    road_routes,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["orders and hubs"])


def _sessions(request: Request):
    store: FleetStore = request.app.state.fleet_store
    if store.sessions is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Order management requires the PostgreSQL data source.",
        )
    return store.sessions


def _route_stops(
    mother: MotherHubRecord,
    subhub: SubHubRecord | None,
    address: str,
    customer: tuple[float, float],
) -> list[dict[str, Any]]:
    stops = [
        {
            "hub_id": mother.id,
            "name": mother.name,
            "stop_type": "MOTHER_HUB",
            "latitude": mother.latitude,
            "longitude": mother.longitude,
        }
    ]
    if subhub is not None:
        stops.append(
            {
                "hub_id": subhub.id,
                "name": subhub.name,
                "stop_type": "SUBHUB",
                "latitude": subhub.latitude,
                "longitude": subhub.longitude,
            }
        )
    stops.append(
        {
            "hub_id": None,
            "name": address,
            "stop_type": "CUSTOMER",
            "latitude": customer[0],
            "longitude": customer[1],
        }
    )
    return stops


def _join_geometry(legs: list[dict[str, Any]]) -> list[list[float]]:
    geometry: list[list[float]] = []
    for leg in legs:
        points = leg["geometry"]
        geometry.extend(points if not geometry else points[1:])
    return geometry


_GENERIC_HUB_WORDS = {
    "mother", "hub", "sub", "mega", "regional", "north", "south", "bengal",
    "town", "station", "route", "delivery", "local", "corridor",
}


def _hub_terms(*names: str | None) -> set[str]:
    """Place words of hub names, e.g. 'Dankuni Mother Hub' -> {'dankuni'}."""
    return {
        word
        for name in names
        for word in re.findall(r"[a-z]{4,}", (name or "").casefold())
        if word not in _GENERIC_HUB_WORDS
    }


def _no_fleet_message(mother: MotherHubRecord) -> str:
    return (
        f"No truck is available at {mother.name}: it has no on-duty driver with an idle "
        "truck right now. Orders are only served from the assigned hub's own fleet."
    )


def _route_match_score(
    driver: DriverRecord, mother_terms: set[str], sub_terms: set[str]
) -> int:
    route = (driver.route_name or "").casefold()
    return 2 * sum(term in route for term in mother_terms) + sum(
        term in route for term in sub_terms
    )


def _available_driver_and_truck(
    session: Session,
    *,
    lock: bool = False,
    mother: MotherHubRecord | None = None,
    subhub: SubHubRecord | None = None,
) -> tuple[DriverRecord, TruckRecord] | None:
    driver_statement = (
        select(DriverRecord)
        .where(DriverRecord.status == "on_duty", DriverRecord.is_removed.is_(False))
        .order_by(
            DriverRecord.rating.desc(),
            DriverRecord.experience_years.desc(),
            DriverRecord.id,
        )
    )
    truck_statement = (
        select(TruckRecord)
        .where(TruckRecord.status == "idle", TruckRecord.is_removed.is_(False))
        .order_by(TruckRecord.id)
    )
    if mother is not None:
        # Only the assigned Mother Hub's own fleet may serve the order.
        hub_facility_id = mother.source_facility_id
        driver_statement = driver_statement.where(
            DriverRecord.home_hub_id == hub_facility_id
        )
        truck_statement = truck_statement.where(
            TruckRecord.home_hub_id == hub_facility_id
        )
    if lock:
        driver_statement = driver_statement.with_for_update(skip_locked=True)
        truck_statement = truck_statement.with_for_update(skip_locked=True)

    drivers = session.scalars(driver_statement).all()
    trucks = session.scalars(truck_statement).all()
    if not drivers or not trucks:
        return None
    if mother is not None:
        # Within the hub's fleet, prefer a driver whose route is around the order's sub-hub;
        # otherwise keep the rating/experience order.
        mother_terms = _hub_terms(mother.name)
        sub_terms = _hub_terms(subhub.name if subhub else None)
        drivers.sort(
            key=lambda driver: -_route_match_score(driver, mother_terms, sub_terms)
        )

    active_order_driver_ids = set(
        session.scalars(
            select(OrderRecord.assigned_driver_id).where(
                OrderRecord.assigned_driver_id.is_not(None),
                OrderRecord.order_status.in_(("ASSIGNED", "IN_TRANSIT")),
            )
        ).all()
    )
    active_order_truck_ids = set(
        session.scalars(
            select(OrderRecord.assigned_truck_id).where(
                OrderRecord.assigned_truck_id.is_not(None),
                OrderRecord.order_status.in_(("ASSIGNED", "IN_TRANSIT")),
            )
        ).all()
    )
    active_trip_driver_ids = set(
        session.scalars(
            select(TripRecord.driver_id).where(
                TripRecord.status.in_(("planned", "in_progress"))
            )
        ).all()
    )
    active_trip_truck_ids = set(
        session.scalars(
            select(TripRecord.truck_id).where(
                TripRecord.status.in_(("planned", "in_progress"))
            )
        ).all()
    )
    for driver in drivers:
        if (
            driver.id in active_order_driver_ids
            or driver.id in active_trip_driver_ids
        ):
            continue
        # A driver only goes out in the truck paired with them; a truck with no driver is never used.
        truck = next(
            (
                truck
                for truck in trucks
                if truck.id not in active_order_truck_ids
                and truck.id not in active_trip_truck_ids
                and truck.driver_id == driver.id
            ),
            None,
        )
        if truck is not None:
            return driver, truck
    return None


def _route_option(
    name: str,
    route_legs: list[dict[str, Any]],
    stops: list[dict[str, Any]],
) -> dict[str, Any]:
    sources = sorted({leg.get("source", "OSM") for leg in route_legs})
    return {
        "name": name,
        "distance_km": round(
            sum(leg["distance_km"] for leg in route_legs), 3
        ),
        "duration_minutes": round(
            sum(
                leg["posted_speed_travel_time_minutes"]
                for leg in route_legs
            ),
            2,
        ),
        "fuel_consumption_liters": None,
        "co2_emissions_kg": None,
        "geometry": _join_geometry(route_legs),
        "stops": stops,
        "source": "+".join(sources),
    }


def _route_options(options: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rank actual route candidates without synthesizing alternate metrics."""
    if not options:
        return []

    distances = [option["distance_km"] for option in options]
    durations = [option["duration_minutes"] for option in options]
    distance_span = max(distances) - min(distances)
    duration_span = max(durations) - min(durations)
    balanced_index = min(
        range(len(options)),
        key=lambda index: (
            (distances[index] - min(distances)) / distance_span
            if distance_span
            else 0
        )
        + (
            (durations[index] - min(durations)) / duration_span
            if duration_span
            else 0
        ),
    )
    fastest_index = min(range(len(options)), key=durations.__getitem__)
    shortest_index = min(range(len(options)), key=distances.__getitem__)

    return [
        {
            **option,
            "recommendations": [
                label
                for label, index in (
                    ("FASTEST", fastest_index),
                    ("SHORTEST", shortest_index),
                    ("BALANCED", balanced_index),
                )
                if index == option_index
            ],
        }
        for option_index, option in enumerate(options)
    ]


def _order_response(session: Session, order: OrderRecord) -> OrderResponse:
    mother = session.get(MotherHubRecord, order.mother_hub_id)
    subhub = session.get(SubHubRecord, order.subhub_id) if order.subhub_id else None
    driver = (
        session.get(DriverRecord, order.assigned_driver_id)
        if order.assigned_driver_id
        else None
    )
    truck = (
        session.get(TruckRecord, order.assigned_truck_id)
        if order.assigned_truck_id
        else None
    )
    saved_route = session.get(OrderRouteRecord, order.order_id)
    trip = trip_for_order(session, order.order_id)
    if mother is None:
        raise HTTPException(status_code=500, detail="The assigned Mother Hub is missing.")
    return OrderResponse(
        id=order.id,
        order_id=order.order_id,
        customer_name=order.customer_name,
        mobile_number=order.mobile_number,
        assigned_driver_id=driver.id if driver else None,
        assigned_driver_name=driver.name if driver else None,
        assigned_truck_id=truck.id if truck else None,
        assigned_truck_registration_number=(
            truck.registration_number if truck else None
        ),
        assigned_truck_vehicle_type=truck.vehicle_type if truck else None,
        customer_address=order.customer_address,
        customer_latitude=order.customer_latitude,
        customer_longitude=order.customer_longitude,
        priority=order.priority,
        mother_hub_id=order.mother_hub_id,
        mother_hub_name=mother.name,
        mother_hub_distance_km=order.mother_hub_distance_km,
        subhub_id=order.subhub_id,
        subhub_name=subhub.name if subhub else None,
        route_type=order.route_type,
        route_distance_km=order.route_distance_km,
        estimated_travel_time_minutes=order.estimated_travel_time_minutes,
        route_coordinates=order.route_coordinates,
        route_options=saved_route.route_options if saved_route else [],
        delivery_charge=order.delivery_charge,
        priority_fee=order.priority_fee,
        total_charge=order.total_charge,
        order_status=order.order_status,
        trip_id=trip.id if trip else None,
        created_at=order.created_at,
        updated_at=order.updated_at,
    )


@router.post(
    "/orders/generate",
    response_model=GeneratedOrderId,
    status_code=status.HTTP_201_CREATED,
)
def generate_order_id(request: Request) -> GeneratedOrderId:
    """Reserve a unique identifier in PostgreSQL before showing the order form."""
    sessions = _sessions(request)
    order_id = f"ORD-{datetime.now(timezone.utc):%Y%m%d}-{uuid.uuid4().hex[:12].upper()}"
    try:
        with sessions.begin() as session:
            session.add(OrderIdReservationRecord(order_id=order_id))
    except SQLAlchemyError as error:
        logger.exception("Could not reserve a customer order ID")
        raise HTTPException(
            status_code=503, detail="Could not reserve an order ID in PostgreSQL."
        ) from error
    return GeneratedOrderId(order_id=order_id)


@router.delete("/orders/{order_id}/reservation", status_code=status.HTTP_204_NO_CONTENT)
def cancel_order_reservation(order_id: str, request: Request) -> Response:
    sessions = _sessions(request)
    with sessions.begin() as session:
        reservation = session.get(
            OrderIdReservationRecord, order_id, with_for_update=True
        )
        if reservation is None:
            raise HTTPException(status_code=404, detail="Order ID reservation not found.")
        session.delete(reservation)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/orders/quote", response_model=OrderQuoteResponse)
def quote_order(body: OrderQuoteRequest, request: Request) -> OrderQuoteResponse:
    """Quote the delivery price for a located address; nothing is created."""
    sessions = _sessions(request)
    address = _resolve_order_address(request, body)
    customer = (address["latitude"], address["longitude"])
    customer_address = address.get("full_address", body.customer_address)
    with sessions() as session:
        mother, _, subhub, route_legs, _ = _plan_route(
            session, customer, customer_address, body.priority, require_fleet=False
        )
    distance_km = sum(leg["distance_km"] for leg in route_legs)
    duration_minutes = sum(
        leg["posted_speed_travel_time_minutes"] for leg in route_legs
    )
    return OrderQuoteResponse(
        mother_hub_name=mother.name,
        subhub_name=subhub.name if subhub else None,
        route_distance_km=distance_km,
        estimated_travel_time_minutes=duration_minutes,
        **price_quote(distance_km, body.priority),
    )


def _resolve_order_address(request: Request, body: Any) -> dict[str, Any]:
    """Resolve the order address the same way for quotes and order placement."""
    try:
        address_records = request.app.state.fleet_store.list_records("addresses")
        if body.address_id:
            address = resolve_address(
                address_records, body.customer_address, body.address_id
            )
        elif body.osm_latitude is not None and body.osm_longitude is not None:
            address = resolve_openstreetmap_coordinates(
                body.customer_address,
                body.osm_latitude,
                body.osm_longitude,
                body.osm_location_method or "suggestion",
            )
        else:
            try:
                address = resolve_address(address_records, body.customer_address)
            except AddressNotFoundError:
                address = (
                    resolve_customer_address(
                        body.customer_address, landmark=body.landmark
                    )
                    if body.landmark
                    else resolve_customer_address(body.customer_address)
                )
    except AddressNotFoundError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except AddressGeocodingError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except GeocoderUnavailableError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    return address


def _plan_route(
    session: Session,
    customer: tuple[float, float],
    customer_address: str,
    priority: str,
    require_fleet: bool,
) -> tuple[
    MotherHubRecord,
    float,
    SubHubRecord | None,
    list[dict[str, Any]],
    list[dict[str, Any]],
]:
    """Pick the mother hub and compute the road legs for an order or a quote."""
    mothers = session.scalars(
        select(MotherHubRecord)
        .where(MotherHubRecord.is_active.is_(True))
        .order_by(MotherHubRecord.id)
    ).all()
    if not mothers:
        raise HTTPException(
            status_code=409, detail="No active Mother Hub is configured."
        )

    mother, mother_distance_km = min(
        (
            (hub, haversine_km((hub.latitude, hub.longitude), customer))
            for hub in mothers
        ),
        key=lambda candidate: candidate[1],
    )
    if require_fleet and _available_driver_and_truck(session, mother=mother) is None:
        raise HTTPException(status_code=409, detail=_no_fleet_message(mother))
    subhub: SubHubRecord | None = None
    route_legs: list[dict[str, Any]]
    route_options: list[dict[str, Any]]
    if priority == "NORMAL":
        subhubs = session.scalars(
            select(SubHubRecord)
            .where(
                SubHubRecord.parent_mother_hub_id == mother.id,
                SubHubRecord.is_active.is_(True),
            )
            .order_by(SubHubRecord.id)
        ).all()
        if not subhubs:
            raise HTTPException(
                status_code=409,
                detail="No active Subhub is assigned to the nearest Mother Hub.",
            )
        candidates: list[tuple[float, SubHubRecord, list[dict[str, Any]]]] = []
        route_error: RoadRouteUnavailableError | None = None
        for candidate in subhubs:
            try:
                legs = [
                    road_route(
                        (mother.latitude, mother.longitude),
                        (candidate.latitude, candidate.longitude),
                    ),
                    road_route(
                        (candidate.latitude, candidate.longitude), customer
                    ),
                ]
            except RoadRouteUnavailableError as error:
                route_error = error
                continue
            candidates.append(
                (sum(leg["distance_km"] for leg in legs), candidate, legs)
            )
        if not candidates:
            if route_error is not None:
                raise HTTPException(status_code=503, detail=str(route_error)) from route_error
            raise HTTPException(
                status_code=503, detail="No routable Subhub delivery path is available."
            )
        candidates.sort(key=lambda item: item[0])
        _, subhub, route_legs = candidates[0]
        route_options = _route_options(
            [
                _route_option(
                    f"Via {candidate.name}",
                    candidate_legs,
                    _route_stops(
                        mother,
                        candidate,
                        customer_address,
                        customer,
                    ),
                )
                for _, candidate, candidate_legs in candidates
            ]
        )
    else:
        try:
            alternatives = road_routes(
                (mother.latitude, mother.longitude), customer
            )
        except RoadRouteUnavailableError as error:
            raise HTTPException(status_code=503, detail=str(error)) from error
        route_legs = [
            min(
                alternatives,
                key=lambda leg: leg["posted_speed_travel_time_minutes"],
            )
        ]
        stops_for_direct = _route_stops(
            mother, None, customer_address, customer
        )
        route_options = _route_options(
            [
                _route_option(
                    f"Route {index + 1}",
                    [alternative],
                    stops_for_direct,
                )
                for index, alternative in enumerate(alternatives)
            ]
        )

    return mother, mother_distance_km, subhub, route_legs, route_options


@router.post(
    "/orders",
    response_model=OrderResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_order(body: OrderCreate, request: Request) -> OrderResponse:
    """Geocode, select hubs, calculate real road legs, and persist the order atomically."""
    sessions = _sessions(request)
    with sessions() as session:
        if session.scalar(
            select(OrderRecord).where(OrderRecord.order_id == body.order_id)
        ):
            raise HTTPException(status_code=409, detail="This Order ID has already been used.")
        reservation = session.get(OrderIdReservationRecord, body.order_id)
        if reservation is None:
            raise HTTPException(
                status_code=404, detail="Generate a valid Order ID before submitting."
            )
        if _available_driver_and_truck(session) is None:
            raise HTTPException(
                status_code=409,
                detail="No available on-duty driver and idle truck are available.",
            )

    address = _resolve_order_address(request, body)
    customer = (address["latitude"], address["longitude"])
    customer_address = address.get("full_address", body.customer_address)

    with sessions() as session:
        mother, mother_distance_km, subhub, route_legs, route_options = _plan_route(
            session, customer, customer_address, body.priority, require_fleet=True
        )

        geometry = _join_geometry(route_legs)
        distance_km = sum(leg["distance_km"] for leg in route_legs)
        duration_minutes = sum(
            leg["posted_speed_travel_time_minutes"] for leg in route_legs
        )
        route_sources = sorted({leg.get("source", "OSM") for leg in route_legs})
        route_source = "+".join(route_sources)
        stops = _route_stops(mother, subhub, customer_address, customer)
        charges = price_quote(distance_km, body.priority)

    try:
        with sessions.begin() as session:
            reservation = session.get(
                OrderIdReservationRecord, body.order_id, with_for_update=True
            )
            if reservation is None:
                if session.scalar(
                    select(OrderRecord).where(OrderRecord.order_id == body.order_id)
                ):
                    raise HTTPException(
                        status_code=409, detail="This Order ID has already been used."
                    )
                raise HTTPException(
                    status_code=404, detail="This Order ID reservation has expired."
                )
            assignment = _available_driver_and_truck(
                session, lock=True, mother=mother, subhub=subhub
            )
            if assignment is None:
                raise HTTPException(status_code=409, detail=_no_fleet_message(mother))
            driver, truck = assignment
            record = OrderRecord(
                order_id=body.order_id,
                customer_name=body.customer_name,
                mobile_number=body.mobile_number,
                assigned_driver_id=driver.id,
                assigned_truck_id=truck.id,
                customer_address=customer_address,
                customer_latitude=customer[0],
                customer_longitude=customer[1],
                priority=body.priority,
                mother_hub_id=mother.id,
                mother_hub_distance_km=mother_distance_km,
                subhub_id=subhub.id if subhub else None,
                route_type="STANDARD" if body.priority == "NORMAL" else "DIRECT",
                route_distance_km=distance_km,
                estimated_travel_time_minutes=duration_minutes,
                route_coordinates=geometry,
                order_status="ASSIGNED",
                delivery_charge=charges["delivery_charge"],
                priority_fee=charges["priority_fee"],
                total_charge=charges["total_charge"],
            )
            session.add(record)
            session.flush()
            session.add(
                OrderRouteRecord(
                    order_id=body.order_id,
                    stops=stops,
                    geometry=geometry,
                    distance_km=distance_km,
                    duration_minutes=duration_minutes,
                    source=route_source,
                    route_options=route_options,
                )
            )
            session.delete(reservation)
            session.flush()
            order_id = record.order_id
    except HTTPException:
        raise
    except SQLAlchemyError as error:
        logger.exception("Could not persist customer order %s", body.order_id)
        raise HTTPException(
            status_code=503, detail="Could not save the order to PostgreSQL."
        ) from error

    with sessions() as session:
        order = session.scalar(select(OrderRecord).where(OrderRecord.order_id == order_id))
        if order is None:
            raise HTTPException(status_code=500, detail="The saved order could not be loaded.")
        # A new order never inherits the driver's route pick from an earlier one.
        request.app.state.dispatch.clear_driver_choice(order.assigned_driver_id)
        return _order_response(session, order)


@router.get("/orders", response_model=list[OrderResponse])
def list_orders(
    request: Request,
    priority: str | None = Query(default=None, pattern="^(NORMAL|URGENT|HIGH|CRITICAL)$"),
    mother_hub_id: str | None = None,
    search: str | None = Query(default=None, max_length=40),
) -> list[OrderResponse]:
    store: FleetStore = request.app.state.fleet_store
    if store.sessions is None:
        return []
    sessions = store.sessions
    with sessions() as session:
        query = select(OrderRecord).order_by(OrderRecord.created_at.desc())
        if priority:
            query = query.where(OrderRecord.priority == priority)
        if mother_hub_id:
            query = query.where(OrderRecord.mother_hub_id == mother_hub_id)
        if search:
            search_text = f"%{search.strip()}%"
            query = query.where(
                or_(
                    OrderRecord.order_id.ilike(search_text),
                    OrderRecord.customer_name.ilike(search_text),
                    OrderRecord.mobile_number.ilike(search_text),
                    OrderRecord.customer_address.ilike(search_text),
                )
            )
        return [_order_response(session, record) for record in session.scalars(query)]


@router.get("/orders/{order_id}", response_model=OrderResponse)
def get_order(order_id: str, request: Request) -> OrderResponse:
    sessions = _sessions(request)
    with sessions() as session:
        order = session.scalar(
            select(OrderRecord).where(OrderRecord.order_id == order_id)
        )
        if order is None:
            raise HTTPException(status_code=404, detail="Order not found.")
        return _order_response(session, order)


@router.get("/orders/{order_id}/route", response_model=OrderRouteResponse)
def get_order_route(order_id: str, request: Request) -> OrderRouteResponse:
    sessions = _sessions(request)
    with sessions() as session:
        route = session.get(OrderRouteRecord, order_id)
        if route is None:
            raise HTTPException(status_code=404, detail="Route not found for this order.")
        return OrderRouteResponse(
            order_id=route.order_id,
            stops=route.stops,
            geometry=route.geometry,
            distance_km=route.distance_km,
            duration_minutes=route.duration_minutes,
            source=route.source,
            route_options=route.route_options,
        )


@router.get("/orders/{order_id}/directions", response_model=OrderDirectionsResponse)
def get_order_directions(order_id: str, request: Request) -> OrderDirectionsResponse:
    """Turn-by-turn steps for the driver. Best effort: needs the OSRM road service."""
    sessions = _sessions(request)
    with sessions() as session:
        route = session.get(OrderRouteRecord, order_id)
        if route is None:
            raise HTTPException(status_code=404, detail="Route not found for this order.")
        points = [(stop["latitude"], stop["longitude"]) for stop in route.stops]
    try:
        steps = road_directions(points)
    except RoadRouteUnavailableError as error:
        return OrderDirectionsResponse(
            order_id=order_id, available=False, message=str(error)
        )
    return OrderDirectionsResponse(
        order_id=order_id,
        available=bool(steps),
        steps=[DirectionStep(**step) for step in steps],
    )


@router.patch("/orders/{order_id}/status", response_model=OrderResponse)
def update_order_status(
    order_id: str, body: OrderStatusUpdate, request: Request
) -> OrderResponse:
    sessions = _sessions(request)
    try:
        with sessions.begin() as session:
            order = session.scalar(
                select(OrderRecord)
                .where(OrderRecord.order_id == order_id)
                .with_for_update()
            )
            if order is None:
                raise HTTPException(status_code=404, detail="Order not found.")
            if body.order_status != order.order_status:
                if body.order_status not in ALLOWED_STATUS_CHANGES[order.order_status]:
                    raise HTTPException(
                        status_code=409,
                        detail=f"An order that is {order.order_status} cannot become {body.order_status}.",
                    )
                order.order_status = body.order_status
                order.updated_at = datetime.now(timezone.utc)
                # The driver's trip (what the plan panel and driver screen show) follows the order.
                if body.order_status == "IN_TRANSIT":
                    start_order_trip(session, order)
                else:
                    finish_order_trip(session, order)
        done_driver = order.assigned_driver_id if body.order_status in ("DELIVERED", "CANCELLED") else None
    except HTTPException:
        raise
    except SQLAlchemyError as error:
        logger.exception("Could not update order status for %s", order_id)
        raise HTTPException(
            status_code=503, detail="Could not update the order in PostgreSQL."
        ) from error

    # The order is over: the driver's route pick belonged to it, so the next order starts fresh.
    request.app.state.dispatch.clear_driver_choice(done_driver)
    return get_order(order_id, request)


@router.get("/hubs", response_model=list[HubResponse])
def list_hubs(request: Request) -> list[HubResponse]:
    sessions = _sessions(request)
    with sessions() as session:
        mothers = session.scalars(
            select(MotherHubRecord).where(MotherHubRecord.is_active.is_(True))
        ).all()
        subhubs = session.scalars(
            select(SubHubRecord).where(SubHubRecord.is_active.is_(True))
        ).all()
        return [
            HubResponse(
                id=hub.id,
                name=hub.name,
                address=hub.address,
                latitude=hub.latitude,
                longitude=hub.longitude,
                hub_type=hub.hub_type,
                is_active=hub.is_active,
            )
            for hub in mothers
        ] + [
            HubResponse(
                id=hub.id,
                name=hub.name,
                address=hub.address,
                latitude=hub.latitude,
                longitude=hub.longitude,
                hub_type=hub.hub_type,
                parent_mother_hub_id=hub.parent_mother_hub_id,
                is_active=hub.is_active,
            )
            for hub in subhubs
        ]


@router.get("/hubs/mother", response_model=list[HubResponse])
def list_mother_hubs(request: Request) -> list[HubResponse]:
    return [hub for hub in list_hubs(request) if hub.hub_type == "mother"]


@router.get("/hubs/sub", response_model=list[HubResponse])
def list_subhubs(request: Request) -> list[HubResponse]:
    return [hub for hub in list_hubs(request) if hub.hub_type == "sub"]
